"""System 4 localized text encoding, width and dictionary calls."""
import sys
import unittest

from test_evenicle2_regressions import compile_and_run, LIBSYS4_CORE
from test_vm_reign_regressions import extract_function

LINK_FLAGS = ["-lz", "-lm"]
if sys.platform == "darwin":
    LINK_FLAGS.extend(["-framework", "CoreFoundation"])


class LocalizedTextTests(unittest.TestCase):
    def test_embedded_encoding_hint_preserves_preloaded_utf8_ain(self):
        functions = "\n".join([
            extract_function("src/system4.c", "set_utf8_release"),
            extract_function("src/system4.c", "set_encoding"),
            extract_function("src/system4.c", "bytes_have_non_ascii"),
            extract_function("src/system4.c", "convert_ain_vm_string"),
            extract_function("src/embedded.c", "apply_host_encoding"),
        ])
        code = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include "system4.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "xsystem4.h"
struct config config;
""" + functions + r"""
int main(void) {
    config.text_encoding = TEXT_ENCODING_AUTO;
    set_utf8_release(true);
    apply_host_encoding("sjis", false);
    // A preloaded UTF-8 script and later resource lookups must use the same bytes.
    struct string *name = cstr_to_string("設定");
    struct string *message = cstr_to_string("开始");
    convert_ain_vm_string(&name);
    convert_ain_vm_string(&message);
    assert(!strcmp(message->text, "\xbf\xaa\xca\xbc"));
    sys4_set_text_gbk(true);
    char *key = sys4_source_strdup("設定");
    assert(!strcmp(name->text, key));
    free(key);
    free_string(name);
    free_string(message);

    set_utf8_release(false);
    apply_host_encoding("gbk", false);
    assert(sys4_text_is_gbk);
    apply_host_encoding("sjis", false);
    assert(!sys4_text_is_gbk);
    set_encoding("gbk");
    apply_host_encoding("sjis", false);
    assert(sys4_text_is_gbk && config.text_encoding == TEXT_ENCODING_GBK);
    apply_host_encoding("sjis", true);
    assert(!sys4_text_is_gbk && config.text_encoding == TEXT_ENCODING_SJIS);
    return 0;
}
"""
        compile_and_run(code, LIBSYS4_CORE, LINK_FLAGS)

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
        compile_and_run(code, LIBSYS4_CORE, LINK_FLAGS)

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
        compile_and_run(code, LIBSYS4_CORE, LINK_FLAGS)
