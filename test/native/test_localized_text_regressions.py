"""System 4 localized text width and dictionary calls."""
import unittest

from test_evenicle2_regressions import compile_and_run, LIBSYS4_CORE
from test_vm_reign_regressions import extract_function


class LocalizedTextTests(unittest.TestCase):
    def test_floating_width_and_font_selection(self):
        width = extract_function("src/hll/ChipmunkSpriteEngine.c", "ChipmunkSpriteEngine_SP_GetTextWidthFloat")
        substitute = extract_function("src/text.c", "fnl_uses_ttf_substitute")
        code = r"""
#include <assert.h>
#include <stdbool.h>
#include <string.h>
#include "system4.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "xsystem4.h"
struct config config;
static bool user_font_loaded[2];
static int text_sprite_ts;
static float gfx_size_text(int *ts, const char *s) {
    assert(ts == &text_sprite_ts && !strcmp(s, "Wi"));
    return 18.625f;
}
#define FONT_GOTHIC 0
""" + width + "\n" + substitute + r"""
int main(void) {
    struct string *s = make_string("Wi", 2);
    assert(ChipmunkSpriteEngine_SP_GetTextWidthFloat(&s) == 18.625f);
    assert(ChipmunkSpriteEngine_SP_GetTextWidthFloat(NULL) == 0);
    free_string(s);
    config.fnl_path = "test.fnl";
    user_font_loaded[0] = true;
    assert(fnl_uses_ttf_substitute());
    config.prefer_fnl_metrics = true;
    assert(!fnl_uses_ttf_substitute());
    sys4_set_text_gbk(true);
    assert(fnl_uses_ttf_substitute());
    sys4_set_text_gbk(false);
    config.fnl_path = NULL;
    assert(fnl_uses_ttf_substitute());
    return 0;
}
"""
        compile_and_run(code, LIBSYS4_CORE, ["-lz", "-lm"])

    def test_replacements_preserve_boundaries_and_reset_per_session(self):
        code = r"""
#include <assert.h>
#include "hll/ReplaceText.c"
static void add(const char *src, const char *dst) {
    struct string *a = make_string(src, strlen(src)), *b = make_string(dst, strlen(dst));
    ReplaceText_AddReplacement(a, b);
    free_string(a);
    free_string(b);
}
int main(void) {
    add("A", "B");
    add("AB", "Full");
    add("B", "never recurse");
    add("X", "");
    add("", "ignored");
    struct string *s = make_string("AB AX", 5);
    struct string *copy = string_ref(s);
    ReplaceText_ReplaceTextExact(&s);
    assert(s == copy);
    ReplaceText_ReplaceText(&s);
    assert(!strcmp(s->text, "Full B"));
    assert(!strcmp(copy->text, "AB AX"));
    free_string(copy);
    free_string(s);
    s = make_string("\x81\x41" "A", 3);
    ReplaceText_ReplaceText(&s);
    assert(!strcmp(s->text, "\x81\x41" "B"));
    free_string(s);
    add("AB", "updated");
    s = make_string("AB", 2);
    assert(ReplaceText_WordExists(s));
    ReplaceText_ReplaceTextExact(&s);
    ReplaceText_ModuleFini();
    assert(!strcmp(s->text, "updated"));
    free_string(s);
    s = make_string("A", 1);
    assert(!ReplaceText_WordExists(s));
    free_string(s);
    ReplaceText_ModuleFini();
    return 0;
}
"""
        compile_and_run(code, LIBSYS4_CORE, ["-lz", "-lm"])
