#!/usr/bin/env python3
"""Host C regression tests for Pascha C++ (DrawField + PastelChime2 + dungeon.c) fixes."""

import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIBSYS4_INC = ROOT / "subprojects/libsys4/include"
LIBSYS4_SRC = ROOT / "subprojects/libsys4/src"


def pkg_cflags(*pkgs: str) -> list[str]:
    return subprocess.check_output(["pkg-config", "--cflags", *pkgs], text=True).split()


def make_minimal_dtx() -> bytes:
    # Minimal valid DTEX v0 file: 1 row, 2 empty columns.
    return b"DTEX" + struct.pack("<iiiiii", 0, 1, 2, 2, 0, 0)


def make_tes(entries: list[list[int]]) -> bytes:
    nr_rows = len(entries)
    nr_cols = len(entries[0]) if nr_rows else 0
    flat = [v for row in entries for v in row]
    return b"TES\0\0\0\0\0" + struct.pack(f"<ii{len(flat)}i", nr_cols, nr_rows, *flat)


def compile_and_run_units(
    units: dict[str, str],
    extra_sources: list[Path],
    extra_flags: list[str] | None = None,
    args: list[str] | None = None,
) -> str:
    cc = shutil.which("cc") or shutil.which("gcc")
    assert cc, "C compiler required"
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        unit_paths: list[Path] = []
        for name, body in units.items():
            p = tmp / name
            p.write_text(body, encoding="utf-8")
            unit_paths.append(p)
        bin_path = tmp / "harness"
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
            *([] if sys.platform == "darwin" else ["-DUSE_GLES"]),
            f"-I{ROOT / 'include'}",
            f"-I{ROOT / 'src'}",
            f"-I{ROOT / 'src/hll'}",
            f"-I{LIBSYS4_INC}",
            *pkg_cflags("sdl2", "cglm"),
            *[str(p) for p in unit_paths],
            *[str(p) for p in extra_sources],
            *(extra_flags or []),
            "-o",
            str(bin_path),
        ]
        res_c = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if res_c.returncode != 0:
            raise AssertionError(f"Compile failed ({res_c.returncode}):\n{res_c.stderr}")
        res_r = subprocess.run([str(bin_path), *(args or [])], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if res_r.returncode != 0:
            raise AssertionError(
                f"Run failed ({res_r.returncode}):\nstdout:\n{res_r.stdout}\nstderr:\n{res_r.stderr}"
            )
        return res_r.stdout


SHARED_GL_AND_GFX_STUBS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "gfx/gl.h"
#include "gfx/gfx.h"
#include "system4.h"
#include "system4/alk.h"
#include "system4/archive.h"
#include "system4/cg.h"
#include "system4/dlf.h"
#include "system4/file.h"
#include "dungeon/dgn.h"
#include "dungeon/dtx.h"
#include "dungeon/dungeon.h"
#include "dungeon/map.h"
#include "dungeon/polyobj.h"
#include "dungeon/renderer.h"
#include "dungeon/tes.h"
#include "cJSON.h"
#include "json.h"
#include "sact.h"
#include "sprite.h"
#include "vm.h"
#include "vm/page.h"
#include "xsystem4.h"

struct config config;
bool scene_is_dirty = false;

static GLuint g_next_id = 10;
int g_map_init_calls = 0;
int g_map_reveal_calls = 0;
int g_renderer_create_calls = 0;
int g_renderer_free_calls = 0;
int g_render_calls = 0;
int g_post_calls = 0;

struct sact_sprite *g_sprites[8];

const char *display_utf0(const char *s) { return s; }
const char *display_sjis0(const char *s) { return s; }

static char *resolve_rel_icase(const char *base_dir, const char *rel) {
    char *copy = strdup(rel);
    char *cur = strdup(base_dir);
    char *p = copy;
    while (*p) {
        char *slash = strchr(p, '/');
        if (slash) *slash = '\0';
        if (*p) {
            char *next = path_join(cur, p);
            if (!file_exists(next)) {
                char *icase = path_get_icase(next);
                if (icase) {
                    free(next);
                    next = icase;
                }
            }
            free(cur);
            cur = next;
        }
        if (!slash) break;
        p = slash + 1;
    }
    free(copy);
    return cur;
}

char *gamedir_path(const char *p) {
    return resolve_rel_icase(config.game_dir ? config.game_dir : ".", p);
}
char *gamedir_path_icase(const char *p) {
    char *resolved = gamedir_path(p);
    if (!file_exists(resolved)) {
        free(resolved);
        return NULL;
    }
    return resolved;
}
char *savedir_path(const char *p) {
    return path_join(config.save_dir ? config.save_dir : ".", p);
}

void scene_register_sprite(struct sprite *sp) { (void)sp; }
void scene_unregister_sprite(struct sprite *sp) { (void)sp; }
struct sact_sprite *sact_try_get_sprite(int sp) {
    if (sp < 0 || sp >= 8) return NULL;
    return g_sprites[sp];
}
struct texture *sprite_get_texture(struct sact_sprite *sp) { return &sp->texture; }

void gfx_init_texture_rgba(struct texture *t, int w, int h, SDL_Color color) {
    (void)color;
    t->handle = g_next_id++;
    t->w = w;
    t->h = h;
}
void gfx_init_texture_blank(struct texture *t, int w, int h) {
    t->handle = g_next_id++;
    t->w = w;
    t->h = h;
}
bool gfx_remap_texture(struct texture *t) { (void)t; return false; }
void gfx_delete_texture(struct texture *t) { if (t) t->handle = 0; }
void gfx_register_reset_callback(gfx_reset_callback cb, void *u) { (void)cb; (void)u; }
void gfx_unregister_reset_callback(gfx_reset_callback cb, void *u) { (void)cb; (void)u; }
GLuint gfx_set_framebuffer(GLenum target, Texture *t, int x, int y, int w, int h) {
    (void)target; (void)t; (void)x; (void)y; (void)w; (void)h;
    return 1;
}
void gfx_reset_framebuffer(GLenum target, GLuint fbo) { (void)target; (void)fbo; }

#ifndef GL_APICALL
#define GL_APICALL
#endif
#ifndef GL_APIENTRY
#define GL_APIENTRY
#endif
GL_APICALL void GL_APIENTRY glActiveTexture(GLenum texture) { (void)texture; }
GL_APICALL void GL_APIENTRY glGenTextures(GLsizei n, GLuint *textures) {
    for (GLsizei i = 0; i < n; i++) textures[i] = g_next_id++;
}
GL_APICALL void GL_APIENTRY glDeleteTextures(GLsizei n, const GLuint *textures) { (void)n; (void)textures; }
GL_APICALL void GL_APIENTRY glBindTexture(GLenum target, GLuint texture) { (void)target; (void)texture; }
GL_APICALL void GL_APIENTRY glTexImage2D(GLenum target, GLint level, GLint internalformat,
    GLsizei width, GLsizei height, GLint border, GLenum format, GLenum type, const void *pixels) {
    (void)target; (void)level; (void)internalformat; (void)width; (void)height;
    (void)border; (void)format; (void)type; (void)pixels;
}
GL_APICALL void GL_APIENTRY glTexParameteri(GLenum target, GLenum pname, GLint param) {
    (void)target; (void)pname; (void)param;
}
GL_APICALL void GL_APIENTRY glGenerateMipmap(GLenum target) { (void)target; }
GL_APICALL void GL_APIENTRY glEnable(GLenum cap) { (void)cap; }
GL_APICALL void GL_APIENTRY glDisable(GLenum cap) { (void)cap; }
GL_APICALL void GL_APIENTRY glClearColor(GLfloat r, GLfloat g, GLfloat b, GLfloat a) {
    (void)r; (void)g; (void)b; (void)a;
}
GL_APICALL void GL_APIENTRY glClear(GLbitfield mask) { (void)mask; }
GL_APICALL void GL_APIENTRY glGenRenderbuffers(GLsizei n, GLuint *rbs) {
    for (GLsizei i = 0; i < n; i++) rbs[i] = g_next_id++;
}
GL_APICALL void GL_APIENTRY glGenFramebuffers(GLsizei n, GLuint *fbs) {
    for (GLsizei i = 0; i < n; i++) fbs[i] = g_next_id++;
}
GL_APICALL void GL_APIENTRY glDeleteFramebuffers(GLsizei n, const GLuint *fbs) { (void)n; (void)fbs; }
GL_APICALL void GL_APIENTRY glBindFramebuffer(GLenum target, GLuint fb) { (void)target; (void)fb; }
GL_APICALL void GL_APIENTRY glFramebufferTexture2D(GLenum target, GLenum att, GLenum textarget, GLuint tex, GLint level) {
    (void)target; (void)att; (void)textarget; (void)tex; (void)level;
}
GL_APICALL void GL_APIENTRY glViewport(GLint x, GLint y, GLsizei w, GLsizei h) { (void)x; (void)y; (void)w; (void)h; }
GL_APICALL void GL_APIENTRY glColorMask(GLboolean r, GLboolean g, GLboolean b, GLboolean a) { (void)r; (void)g; (void)b; (void)a; }
GL_APICALL void GL_APIENTRY glInvalidateFramebuffer(GLenum target, GLsizei numAttachments, const GLenum *attachments) {
    (void)target; (void)numAttachments; (void)attachments;
}
GL_APICALL void GL_APIENTRY glDeleteRenderbuffers(GLsizei n, const GLuint *rbs) { (void)n; (void)rbs; }
GL_APICALL void GL_APIENTRY glBindRenderbuffer(GLenum target, GLuint rb) { (void)target; (void)rb; }
GL_APICALL void GL_APIENTRY glRenderbufferStorage(GLenum target, GLenum fmt, GLsizei w, GLsizei h) {
    (void)target; (void)fmt; (void)w; (void)h;
}
GL_APICALL void GL_APIENTRY glFramebufferRenderbuffer(GLenum target, GLenum att, GLenum rbtarget, GLuint rb) {
    (void)target; (void)att; (void)rbtarget; (void)rb;
}
GL_APICALL GLenum GL_APIENTRY glCheckFramebufferStatus(GLenum target) {
    (void)target;
    return GL_FRAMEBUFFER_COMPLETE;
}

struct alk_archive *alk_open(const char *path, int flags, int *error) {
    (void)path; (void)flags;
    if (error) *error = ARCHIVE_FILE_ERROR;
    return NULL;
}
struct cg *cg_load_data(struct archive_data *dfile) { (void)dfile; return NULL; }
struct cg *cg_load_buffer(uint8_t *data, size_t size) { (void)data; (void)size; return NULL; }
void cg_free(struct cg *cg) { (void)cg; }
struct dlf_archive *dlf_open(const char *p, int f, int *e) { (void)p; (void)f; (void)e; return NULL; }
struct polyobj *polyobj_load(const char *p) { (void)p; return NULL; }
void polyobj_free(struct polyobj *p) { (void)p; }
struct dungeon_map *dungeon_map_create(enum draw_dungeon_version v) { (void)v; return NULL; }
void dungeon_map_free(struct dungeon_map *m) { (void)m; }
void dungeon_map_init(struct dungeon_context *c) { (void)c; g_map_init_calls++; }
void dungeon_map_on_gl_reset(struct dungeon_context *c) { (void)c; }
void dungeon_map_reveal(struct dungeon_context *c, int x, int y, int z, bool f) {
    (void)c; (void)x; (void)y; (void)z; (void)f;
    g_map_reveal_calls++;
}
void dungeon_map_hide(struct dungeon_context *c, int x, int y, int z) { (void)c; (void)x; (void)y; (void)z; }

struct dungeon_renderer {
    int magic;
    struct dtx *dtx;
};
struct dungeon_renderer *dungeon_renderer_create(
    enum draw_dungeon_version v, int n, struct dtx *dtx, GLuint *e, int ne, struct polyobj *po) {
    (void)v; (void)n; (void)e; (void)ne; (void)po;
    assert(dtx != NULL);
    struct dungeon_renderer *r = calloc(1, sizeof(*r));
    r->magic = 0x52454e44;
    r->dtx = dtx;
    g_renderer_create_calls++;
    return r;
}
void dungeon_renderer_free(struct dungeon_renderer *r) {
    if (r) {
        assert(r->magic == 0x52454e44);
        g_renderer_free_calls++;
        free(r);
    }
}
void dungeon_renderer_reset_gl(struct dungeon_renderer *r, struct dtx *d, GLuint *e, int ne, struct polyobj *po) {
    (void)r; (void)d; (void)e; (void)ne; (void)po;
}
bool dungeon_renderer_has_event_textures(const struct dungeon_renderer *r) { (void)r; return false; }
void dungeon_renderer_render(
    struct dungeon_renderer *r, struct dgn_cell **c, int nc,
    struct drawfield_character *ch, mat4 v, mat4 p) {
    (void)c; (void)nc; (void)ch; (void)v; (void)p;
    assert(r && r->magic == 0x52454e44);
    g_render_calls++;
}
void dungeon_renderer_run_post_processing(struct dungeon_renderer *r, struct texture *s, struct texture *d) {
    (void)r; (void)s; (void)d;
    g_post_calls++;
}

struct page *realloc_array(struct page *s, int r, union vm_value *d, enum ain_data_type t, int st, bool i) {
    (void)s; (void)r; (void)d; (void)t; (void)st; (void)i;
    return NULL;
}
_Noreturn void _vm_error(const char *fmt, ...) { (void)fmt; abort(); }
cJSON *sact_sprite_to_json(struct sact_sprite *sp, bool v) { (void)sp; (void)v; return NULL; }
cJSON *cJSON_CreateObject(void) { return NULL; }
cJSON *cJSON_CreateArray(void) { return NULL; }
cJSON *cJSON_CreateNumber(double n) { (void)n; return NULL; }
void cJSON_AddItemToObject(cJSON *o, const char *s, cJSON *i) { (void)o; (void)s; (void)i; }
void cJSON_AddItemToObjectCS(cJSON *o, const char *s, cJSON *i) { (void)o; (void)s; (void)i; }
void cJSON_AddItemToArray(cJSON *a, cJSON *i) { (void)a; (void)i; }
cJSON *cJSON_AddNumberToObject(cJSON *o, const char *n, double v) { (void)o; (void)n; (void)v; return NULL; }
cJSON *cJSON_AddBoolToObject(cJSON *o, const char *n, cJSON_bool v) { (void)o; (void)n; (void)v; return NULL; }
cJSON *cJSON_AddStringToObject(cJSON *o, const char *n, const char *v) { (void)o; (void)n; (void)v; return NULL; }
cJSON *num3_to_json(double a, double b, double c) { (void)a; (void)b; (void)c; return NULL; }
cJSON *num3_to_json_object(const char *ka, double a, const char *kb, double b, const char *kc, double c) {
    (void)ka; (void)a; (void)kb; (void)b; (void)kc; (void)c; return NULL;
}
"""


class PaschaCppDungeonRegressionsTest(unittest.TestCase):
    def test_tes_case_insensitive_sibling_lookup(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            game_dir = Path(tmpdir)
            dtx_bytes = make_minimal_dtx()

            # Case 1: lowercase .dtx + uppercase .TES
            d1 = game_dir / "Dungeon"
            d1.mkdir()
            (d1 / "stage01.dtx").write_bytes(dtx_bytes)
            (d1 / "stage01.TES").write_bytes(make_tes([[11, 12], [21, 22]]))

            # Case 2: uppercase dir + uppercase .DTX + uppercase .TES (raw ISO extract)
            d2 = game_dir / "UPPERDIR"
            d2.mkdir()
            (d2 / "STAGE02.DTX").write_bytes(dtx_bytes)
            (d2 / "STAGE02.TES").write_bytes(make_tes([[31, 32], [41, 42]]))

            # Case 3: lowercase .dtx + uppercase stem & ext .TES
            (d1 / "stage03.dtx").write_bytes(dtx_bytes)
            (d1 / "STAGE03.TES").write_bytes(make_tes([[51, 52], [61, 62]]))

            # Case 4: exact lowercase .dtx + .tes fast path
            (d1 / "stage04.dtx").write_bytes(dtx_bytes)
            (d1 / "stage04.tes").write_bytes(make_tes([[71, 72], [81, 82]]))

            # Case 5: .dtx without any .tes sibling
            (d1 / "stage05.dtx").write_bytes(dtx_bytes)

            # Case 6: corrupt .dtx
            (d1 / "corrupt.dtx").write_bytes(b"BAD!")

            main_c = r"""
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include "dungeon/dgn.h"
#include "dungeon/dungeon.h"
#include "dungeon/tes.h"
#include "xsystem4.h"

void dgn_paint_step(struct dgn *d, int x, int z) { (void)d; (void)x; (void)z; }
struct dgn *dgn_generate_drawdungeon2(int n) { (void)n; return NULL; }

extern int g_renderer_create_calls;
extern int g_renderer_free_calls;

int main(int argc, char **argv) {
    assert(argc == 2);
    config.game_dir = argv[1];

    struct dungeon_context *ctx = dungeon_context_create(DRAW_FIELD, 64, 48);
    assert(ctx != NULL);

    // 1. stage01.dtx -> stage01.TES (uppercase .TES on case-sensitive Linux FS)
    assert(dungeon_load_texture(ctx, "Dungeon/stage01.dtx"));
    assert(ctx->dtx != NULL && ctx->renderer != NULL);
    assert(ctx->tes != NULL);
    assert(tes_get(ctx->tes, 0, 0) == 11 && tes_get(ctx->tes, 1, 1) == 22);
    assert(!ctx->loaded); // no dgn yet

    // 2. UPPERDIR/STAGE02.DTX + STAGE02.TES accessed via lowercase path
    assert(dungeon_load_texture(ctx, "upperdir/stage02.dtx"));
    assert(ctx->tes != NULL);
    assert(tes_get(ctx->tes, 0, 0) == 31 && tes_get(ctx->tes, 1, 1) == 42);

    // 3. stage03.dtx + STAGE03.TES (mismatched stem and extension case)
    assert(dungeon_load_texture(ctx, "Dungeon/stage03.dtx"));
    assert(ctx->tes != NULL);
    assert(tes_get(ctx->tes, 0, 0) == 51 && tes_get(ctx->tes, 1, 1) == 62);

    // 4. stage04.dtx + stage04.tes (exact lowercase fast path)
    assert(dungeon_load_texture(ctx, "Dungeon/stage04.dtx"));
    assert(ctx->tes != NULL);
    assert(tes_get(ctx->tes, 0, 0) == 71 && tes_get(ctx->tes, 1, 1) == 82);

    // 5. stage05.dtx with no .tes clears previous ctx->tes cleanly
    assert(dungeon_load_texture(ctx, "Dungeon/stage05.dtx"));
    assert(ctx->dtx != NULL && ctx->renderer != NULL);
    assert(ctx->tes == NULL);

    // 6. Corrupt .dtx clears ctx->dtx, frees ctx->renderer, and resets ctx->loaded = false
    dungeon_set_dgn(ctx, dgn_new(2, 1, 2));
    assert(ctx->loaded == true);
    int frees_before = g_renderer_free_calls;
    assert(!dungeon_load_texture(ctx, "Dungeon/corrupt.dtx"));
    assert(ctx->dtx == NULL && ctx->renderer == NULL && ctx->loaded == false);
    assert(g_renderer_free_calls == frees_before + 1);

    ctx->plugin.free(&ctx->plugin);
    assert(g_renderer_create_calls == g_renderer_free_calls);
    puts("OK");
    return 0;
}
"""
            out = compile_and_run_units(
                {
                    "stubs.c": SHARED_GL_AND_GFX_STUBS,
                    "main.c": main_c,
                },
                [
                    ROOT / "src/dungeon/dungeon.c",
                    ROOT / "src/dungeon/dgn.c",
                    ROOT / "src/dungeon/dtx.c",
                    ROOT / "src/dungeon/tes.c",
                    ROOT / "src/dungeon/mtrand43.c",
                    LIBSYS4_SRC / "buffer.c",
                    LIBSYS4_SRC / "file.c",
                    LIBSYS4_SRC / "string.c",
                    LIBSYS4_SRC / "system.c",
                    LIBSYS4_SRC / "utfsjis.c",
                ],
                extra_flags=["-lm"],
                args=[str(game_dir)],
            )
            self.assertEqual(out.strip().splitlines()[-1], "OK")

    def test_pastelchime2_auto_dungeon_and_data_load_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root_dir = Path(tmpdir)
            game_dir = root_dir / "game"
            save_dir = root_dir / "save"
            (game_dir / "Dungeon").mkdir(parents=True)
            save_dir.mkdir(parents=True)
            (game_dir / "Dungeon" / "Field01.dtx").write_bytes(make_minimal_dtx())
            (game_dir / "Dungeon" / "FIELD01.TES").write_bytes(make_tes([[99, 100]]))
            (game_dir / "Dungeon" / "corrupt.dgn").write_bytes(b"NOPE")

            vm_stubs = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "system4.h"
#include "system4/ain.h"
#include "system4/string.h"
#include "sact.h"
#include "vm.h"
#include "vm/heap.h"
#include "vm/page.h"

struct ain *ain = NULL;
struct vm_pointer *heap = NULL;

static struct page *g_heap_pages[4096];
static int g_next_heap_slot = 1;
int g_delete_page_vars_calls = 0;
int g_free_page_calls = 0;

struct page *alloc_page(enum page_type type, int type_index, int nr_vars) {
    struct page *p = calloc(1, sizeof(*p) + (size_t)nr_vars * sizeof(union vm_value));
    p->type = type;
    p->index = type_index;
    p->nr_vars = nr_vars;
    return p;
}
struct page *copy_page(struct page *p) { (void)p; return NULL; }
void free_page(struct page *p) {
    if (p) {
        g_free_page_calls++;
        free(p);
    }
}
void delete_page_vars(struct page *p) {
    if (!p) return;
    g_delete_page_vars_calls++;
    if (p->type == STRUCT_PAGE && ain) {
        struct ain_struct *s = &ain->structures[p->index];
        for (int i = 0; i < p->nr_vars && i < s->nr_members; i++) {
            enum ain_data_type t = s->members[i].type.data;
            if (t == AIN_STRUCT || t == AIN_ARRAY_STRUCT) {
                int slot = p->values[i].i;
                if (slot > 0 && slot < 4096 && g_heap_pages[slot]) {
                    struct page *child = g_heap_pages[slot];
                    g_heap_pages[slot] = NULL;
                    delete_page_vars(child);
                    free_page(child);
                }
            }
        }
    }
}
void delete_page(int slot) {
    if (slot > 0 && slot < 4096 && g_heap_pages[slot]) {
        free(g_heap_pages[slot]);
        g_heap_pages[slot] = NULL;
    }
}
int heap_alloc_page(struct page *p) {
    assert(g_next_heap_slot < 4096);
    int slot = g_next_heap_slot++;
    g_heap_pages[slot] = p;
    return slot;
}
struct page *heap_get_page(int slot) {
    if (slot <= 0 || slot >= 4096) return NULL;
    return g_heap_pages[slot];
}
void heap_set_page(int slot, struct page *p) {
    assert(slot > 0 && slot < 4096);
    g_heap_pages[slot] = p;
}
int heap_alloc_string(struct string *s) { (void)s; return 0; }
struct string *heap_get_string(int slot) { (void)slot; return &EMPTY_STRING; }
void variable_set(struct page *page, int varno, enum ain_data_type type, union vm_value val) {
    (void)type;
    page->values[varno] = val;
}
struct page *array_pushback(struct page *a, union vm_value v, enum ain_data_type t, int st) {
    (void)a; (void)v; (void)t; (void)st;
    return NULL;
}
Uint32 SDL_GetTicks(void) { return 12345u; }
int sact_SP_GetShow(int n) { (void)n; return 0; }
int sact_SP_SetShow(int n, int s) { (void)n; (void)s; return 1; }
int sact_SP_GetPosX(int n) { (void)n; return 0; }
int sact_SP_GetPosY(int n) { (void)n; return 0; }
int sact_SP_SetPos(int n, int x, int y) { (void)n; (void)x; (void)y; return 1; }
int sact_SP_GetWidth(int n) { (void)n; return 0; }
int sact_SP_GetHeight(int n) { (void)n; return 0; }
"""

            tu_pastel = r"""
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "dungeon/dtx.h"
#include "dungeon/dungeon.h"
#include "dungeon/renderer.h"
#include "dungeon/tes.h"
#include "hll/PastelChime2.c"

extern int g_map_init_calls;
extern int g_map_reveal_calls;
extern int g_renderer_create_calls;
extern int g_renderer_free_calls;
extern int g_render_calls;
extern int g_post_calls;
extern int g_delete_page_vars_calls;
extern int g_free_page_calls;
extern struct sact_sprite *g_sprites[8];

static int add_struct_with_members(struct ain *a, const char *name,
                                   const char *const *member_names,
                                   const enum ain_data_type *member_types,
                                   const int *member_structs,
                                   int count) {
    int idx = ain_add_struct(a, name);
    struct ain_struct *s = &a->structures[idx];
    s->nr_members = count;
    s->members = calloc(count, sizeof(*s->members));
    for (int i = 0; i < count; i++) {
        s->members[i].name = strdup(member_names[i]);
        s->members[i].type.data = member_types[i];
        s->members[i].type.struc = member_structs ? member_structs[i] : -1;
    }
    return idx;
}

static struct page *make_dci_page(int dci_struct_no) {
    struct page *dci = alloc_page(STRUCT_PAGE, dci_struct_no, 6);
    for (int i = 0; i < 6; i++) {
        dci->values[i].i = heap_alloc_page(alloc_page(ARRAY_PAGE, AIN_ARRAY_STRUCT, 0));
    }
    return dci;
}

static struct page *make_dungeon_page(int dungeon_struct_no, int dsd_struct_no, int xyz_struct_no,
                                      int sx, int sy, int sz) {
    struct page *xyz = alloc_page(STRUCT_PAGE, xyz_struct_no, 3);
    xyz->values[0].i = sx;
    xyz->values[1].i = sy;
    xyz->values[2].i = sz;

    struct page *dsd = alloc_page(STRUCT_PAGE, dsd_struct_no, 1);
    dsd->values[0].i = heap_alloc_page(xyz);

    struct page *dungeon = alloc_page(STRUCT_PAGE, dungeon_struct_no, 1);
    dungeon->values[0].i = heap_alloc_page(dsd);
    return dungeon;
}

static void write_custom_dsd(int id, struct page *dsd_page, size_t trailing_bytes) {
    struct buffer w;
    buffer_init(&w, NULL, 0);
    buffer_write_int32(&w, 0);
    buffer_write_int32(&w, 0);
    buffer_write_int32(&w, 0);
    buffer_write_int32(&w, 0);
    buffer_write_int32(&w, 0x20);
    size_t data_size_loc = reserve_int32(&w);
    buffer_write_int32(&w, 0);
    buffer_write_int32(&w, 0);
    write_struct(&w, dsd_page, true);
    for (size_t i = 0; i < trailing_bytes; i++)
        buffer_write_int8(&w, 0);
    buffer_write_int32_at(&w, data_size_loc, (uint32_t)(w.index - 0x20));
    char *path = dungeon_data_path(id);
    assert(file_write(path, w.buf, w.index));
    free(path);
    free(w.buf);
}

static struct dungeon_context *attach_drawfield_sprite(struct sact_sprite *sp, int slot) {
    memset(sp, 0, sizeof(*sp));
    struct dungeon_context *ctx = dungeon_context_create(DRAW_FIELD, 64, 48);
    ctx->draw_enabled = true;
    sp->plugin = &ctx->plugin;
    g_sprites[slot] = sp;
    PastelChime2_Field_SetSprite(slot);
    return ctx;
}

int main(int argc, char **argv) {
    assert(argc == 3);
    config.game_dir = argv[1];
    config.save_dir = argv[2];

    // Build minimal AIN struct metadata required by PastelChime2.c.
    ain = ain_new(4, 0);
    const char *pos_names[] = {"x", "y"};
    const enum ain_data_type pos_types[] = {AIN_INT, AIN_INT};
    int pos_no = add_struct_with_members(ain, "pos_t", pos_names, pos_types, NULL, 2);

    const char *dci_names[] = {
        "aposItem", "aposEnemy", "aposTrap",
        "aposNoTreasure", "aposNoMonster", "aposNoTrap",
    };
    const enum ain_data_type dci_types[] = {
        AIN_ARRAY_STRUCT, AIN_ARRAY_STRUCT, AIN_ARRAY_STRUCT,
        AIN_ARRAY_STRUCT, AIN_ARRAY_STRUCT, AIN_ARRAY_STRUCT,
    };
    const int dci_structs[] = {pos_no, pos_no, pos_no, pos_no, pos_no, pos_no};
    int dci_no = add_struct_with_members(ain, "dci_t", dci_names, dci_types, dci_structs, 6);

    const char *xyz_names[] = {"x", "y", "z"};
    const enum ain_data_type xyz_types[] = {AIN_INT, AIN_INT, AIN_INT};
    int xyz_no = add_struct_with_members(ain, "xyz_t", xyz_names, xyz_types, NULL, 3);

    const char *dsd_names[] = {"xyzMapSize"};
    const enum ain_data_type dsd_types[] = {AIN_STRUCT};
    const int dsd_structs[] = {xyz_no};
    int dsd_no = add_struct_with_members(ain, "dsd_t", dsd_names, dsd_types, dsd_structs, 1);

    const char *dgn_names[] = {"m_dsd"};
    const enum ain_data_type dgn_types[] = {AIN_STRUCT};
    const int dgn_structs[] = {dsd_no};
    int dungeon_no = add_struct_with_members(ain, "dungeon_t", dgn_names, dgn_types, dgn_structs, 1);

    struct page *dci = make_dci_page(dci_no);

    // ------------------------------------------------------------------
    // A. LoadTexture FIRST, then AutoDungeonE_Create (previously stayed loaded=false -> black viewport)
    // ------------------------------------------------------------------
    struct sact_sprite sp1;
    struct dungeon_context *ctx1 = attach_drawfield_sprite(&sp1, 1);
    assert(dungeon_load_texture(ctx1, "Dungeon/Field01.dtx"));
    assert(ctx1->dtx != NULL && ctx1->renderer != NULL && ctx1->tes != NULL);
    assert(tes_get(ctx1->tes, 0, 0) == 99 && tes_get(ctx1->tes, 0, 1) == 100);
    assert(!ctx1->loaded);

    g_render_calls = g_post_calls = 0;
    ctx1->plugin.update(&sp1);
    assert(g_render_calls == 0 && g_post_calls == 0);

    struct dungeon_renderer *saved_renderer = ctx1->renderer;
    int map_inits_before = g_map_init_calls;
    int ent_x = -1, ent_y = -1;
    PastelChime2_AutoDungeonE_Create(1, &ent_x, &ent_y, 3, 1, 1, 16, 16, 10, &dci);
    assert(ctx1->dgn != NULL);
    assert(ctx1->renderer == saved_renderer);
    assert(g_map_init_calls == map_inits_before + 1);
    assert(ctx1->loaded == true);

    ctx1->plugin.update(&sp1);
    assert(g_render_calls == 1 && g_post_calls == 1);

    // Save this dungeon (with 2 walked cells) to P2DGN007.DSD for DungeonDataLoad tests.
    dgn_cell_at(ctx1->dgn, 1, 1, 1)->walked = 1;
    dgn_cell_at(ctx1->dgn, 2, 1, 2)->walked = 1;
    struct page *dungeon_page = make_dungeon_page(
        dungeon_no, dsd_no, xyz_no,
        (int)ctx1->dgn->size_x, (int)ctx1->dgn->size_y, (int)ctx1->dgn->size_z);
    assert(PastelChime2_DungeonDataSave(7, &dungeon_page));

    // Also verify AutoDungeonE_Create creates ctx->renderer if ctx->dtx != NULL && ctx->renderer == NULL.
    dungeon_renderer_free(ctx1->renderer);
    ctx1->renderer = NULL;
    ctx1->loaded = false;
    int creates_before = g_renderer_create_calls;
    PastelChime2_AutoDungeonE_Create(1, &ent_x, &ent_y, 3, 1, 1, 16, 16, 10, &dci);
    assert(ctx1->renderer != NULL);
    assert(g_renderer_create_calls == creates_before + 1);
    assert(ctx1->loaded == true);

    // ------------------------------------------------------------------
    // B. AutoDungeonE_Create FIRST (ctx->dtx == NULL -> no crash, loaded=false), then LoadTexture
    // ------------------------------------------------------------------
    struct sact_sprite sp2;
    struct dungeon_context *ctx2 = attach_drawfield_sprite(&sp2, 2);
    assert(ctx2->dtx == NULL && ctx2->renderer == NULL);
    PastelChime2_AutoDungeonE_Create(1, &ent_x, &ent_y, 3, 1, 1, 16, 16, 10, &dci);
    assert(ctx2->dgn != NULL);
    assert(ctx2->renderer == NULL);
    assert(ctx2->loaded == false);
    g_render_calls = g_post_calls = 0;
    ctx2->plugin.update(&sp2);
    assert(g_render_calls == 0);

    assert(dungeon_load_texture(ctx2, "Dungeon/Field01.dtx"));
    assert(ctx2->dtx != NULL && ctx2->renderer != NULL && ctx2->loaded == true);
    ctx2->plugin.update(&sp2);
    assert(g_render_calls == 1 && g_post_calls == 1);

    // ------------------------------------------------------------------
    // C. LoadTexture FIRST, then DungeonDataLoad (previously stayed loaded=false -> black viewport)
    // ------------------------------------------------------------------
    struct sact_sprite sp3;
    struct dungeon_context *ctx3 = attach_drawfield_sprite(&sp3, 3);
    assert(dungeon_load_texture(ctx3, "Dungeon/Field01.dtx"));
    assert(!ctx3->loaded);
    saved_renderer = ctx3->renderer;
    map_inits_before = g_map_init_calls;
    g_map_reveal_calls = 0;
    assert(PastelChime2_DungeonDataLoad(7, &dungeon_page));
    assert(ctx3->dgn != NULL && ctx3->dgn->size_x == 16 && ctx3->dgn->size_y == 3 && ctx3->dgn->size_z == 16);
    assert(ctx3->renderer == saved_renderer);
    assert(g_map_init_calls == map_inits_before + 1);
    assert(g_map_reveal_calls == 2);
    assert(ctx3->loaded == true);

    g_render_calls = g_post_calls = 0;
    ctx3->plugin.update(&sp3);
    assert(g_render_calls == 1 && g_post_calls == 1);

    // Verify DungeonDataLoad creates ctx->renderer if ctx->dtx != NULL && ctx->renderer == NULL.
    dungeon_renderer_free(ctx3->renderer);
    ctx3->renderer = NULL;
    ctx3->loaded = false;
    creates_before = g_renderer_create_calls;
    assert(PastelChime2_DungeonDataLoad(7, &dungeon_page));
    assert(ctx3->renderer != NULL);
    assert(g_renderer_create_calls == creates_before + 1);
    assert(ctx3->loaded == true);

    // ------------------------------------------------------------------
    // C2. Rejected DungeonDataLoad must preserve active metadata AND dungeon cells,
    //     and release temporary m_dsd + nested pages cleanly.
    // ------------------------------------------------------------------
    dgn_cell_at(ctx3->dgn, 3, 1, 4)->floor = 42;
    struct page *bad_dim_page = make_dungeon_page(dungeon_no, dsd_no, xyz_no, 0, 3, 16);
    assert(PastelChime2_DungeonDataSave(8, &bad_dim_page));
    struct page *small_page = make_dungeon_page(dungeon_no, dsd_no, xyz_no, 4, 1, 4);
    struct page *small_dsd = heap_get_page(small_page->values[0].i);
    write_custom_dsd(9, small_dsd, 10);   // truncated cell payload (< 1 + 128 bytes)
    write_custom_dsd(10, small_dsd, 129); // cell count mismatch (1 cell vs 16 expected)

    int orig_m_dsd_slot = dungeon_page->values[0].i;
    struct dgn *orig_dgn = ctx3->dgn;
    for (int bad_id = 8; bad_id <= 10; bad_id++) {
        int del_before = g_delete_page_vars_calls;
        int free_before = g_free_page_calls;
        assert(!PastelChime2_DungeonDataLoad(bad_id, &dungeon_page));
        // Temporary m_dsd AND its nested xyzMapSize struct were freed.
        assert(g_delete_page_vars_calls >= del_before + 2);
        assert(g_free_page_calls >= free_before + 2);
        // Active dungeon metadata is completely preserved.
        assert(dungeon_page->values[0].i == orig_m_dsd_slot);
        struct page *cur_dsd = heap_get_page(orig_m_dsd_slot);
        struct page *cur_xyz = heap_get_page(cur_dsd->values[0].i);
        assert(cur_xyz->values[0].i == 16 && cur_xyz->values[1].i == 3 && cur_xyz->values[2].i == 16);
        // Active dungeon cells and loaded state are completely preserved.
        assert(ctx3->dgn == orig_dgn);
        assert(ctx3->dgn->size_x == 16 && ctx3->dgn->size_y == 3 && ctx3->dgn->size_z == 16);
        assert(dgn_cell_at(ctx3->dgn, 3, 1, 4)->floor == 42);
        assert(dgn_cell_at(ctx3->dgn, 1, 1, 1)->walked == 1);
        assert(ctx3->loaded == true);
    }

    // Corrupt dungeon_load_dungeon clears ctx->dgn and resets ctx->loaded = false.
    assert(!dungeon_load_dungeon(ctx3, "Dungeon/corrupt.dgn", 0));
    assert(ctx3->dgn == NULL && ctx3->loaded == false);

    // ------------------------------------------------------------------
    // D. DungeonDataLoad FIRST (ctx->dtx == NULL -> no crash, loaded=false), then LoadTexture
    // ------------------------------------------------------------------
    struct sact_sprite sp4;
    struct dungeon_context *ctx4 = attach_drawfield_sprite(&sp4, 4);
    assert(PastelChime2_DungeonDataLoad(7, &dungeon_page));
    assert(ctx4->dgn != NULL && ctx4->renderer == NULL && ctx4->loaded == false);
    g_render_calls = g_post_calls = 0;
    ctx4->plugin.update(&sp4);
    assert(g_render_calls == 0);

    assert(dungeon_load_texture(ctx4, "Dungeon/Field01.dtx"));
    assert(ctx4->dtx != NULL && ctx4->renderer != NULL && ctx4->loaded == true);
    ctx4->plugin.update(&sp4);
    assert(g_render_calls == 1 && g_post_calls == 1);

    ctx1->plugin.free(&ctx1->plugin);
    ctx2->plugin.free(&ctx2->plugin);
    ctx3->plugin.free(&ctx3->plugin);
    ctx4->plugin.free(&ctx4->plugin);
    assert(g_renderer_create_calls == g_renderer_free_calls);
    PastelChime2_ModuleFini();
    puts("OK");
    return 0;
}
"""
            out = compile_and_run_units(
                {
                    "stubs.c": SHARED_GL_AND_GFX_STUBS,
                    "vm_stubs.c": vm_stubs,
                    "tu_pastel.c": tu_pastel,
                },
                [
                    ROOT / "src/dungeon/dungeon.c",
                    ROOT / "src/dungeon/dgn.c",
                    ROOT / "src/dungeon/dtx.c",
                    ROOT / "src/dungeon/generator.c",
                    ROOT / "src/dungeon/tes.c",
                    ROOT / "src/dungeon/mtrand43.c",
                    LIBSYS4_SRC / "ain.c",
                    LIBSYS4_SRC / "buffer.c",
                    LIBSYS4_SRC / "file.c",
                    LIBSYS4_SRC / "hashtable.c",
                    LIBSYS4_SRC / "instructions.c",
                    LIBSYS4_SRC / "mt19937int.c",
                    LIBSYS4_SRC / "string.c",
                    LIBSYS4_SRC / "system.c",
                    LIBSYS4_SRC / "utfsjis.c",
                    LIBSYS4_SRC / "zlib.c",
                ],
                extra_flags=["-lz", "-lm"],
                args=[str(game_dir), str(save_dir)],
            )
            self.assertEqual(out.strip().splitlines()[-1], "OK")


if __name__ == "__main__":
    unittest.main()
