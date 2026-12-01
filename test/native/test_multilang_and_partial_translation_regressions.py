#!/usr/bin/env python3
"""Comprehensive native regression tests for multilingual, English, and partial-translation
fixes across xsystem4/libsys4, xsystem35, and system3."""

from pathlib import Path
import subprocess
import tempfile
import unittest

from test_evenicle2_regressions import LIBSYS4_CORE, ROOT, compile_and_run

REPO = ROOT.parent
LIBSYS4_SRC = ROOT / "subprojects" / "libsys4" / "src"
XSYS35_SRC = REPO / "xsystem35" / "src"
SYS3_BUILD = Path("/root/Rance10_CN/host-build/system3")
SYS3_UPSTREAM = SYS3_BUILD / "_deps" / "system3_source-src" / "src"


def _pkg_flags(pkg: str, flag: str) -> list[str]:
    out = subprocess.check_output(["pkg-config", flag, pkg], text=True).strip()
    return out.split() if out else []


def _compile_and_run_c(code: str, sources: list[Path], include_dirs: list[Path], extra_flags: list[str] | None = None) -> str:
    with tempfile.TemporaryDirectory(prefix="multilang_c_") as td:
        src = Path(td) / "harness.c"
        exe = Path(td) / "harness"
        src.write_text(code, encoding="utf-8")
        cmd = [
            "cc", "-std=gnu11", "-O1", "-g", "-fsanitize=address,undefined",
            *[f"-I{d}" for d in include_dirs],
            str(src), *[str(s) for s in sources],
            "-o", str(exe),
            *(extra_flags or []),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise AssertionError(f"Compile failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        run = subprocess.run([str(exe)], capture_output=True, text=True)
        if run.returncode != 0:
            raise AssertionError(f"Run failed (rc={run.returncode}):\nSTDOUT:\n{run.stdout}\nSTDERR:\n{run.stderr}")
        return run.stdout.strip()


def _compile_and_run_cpp(code: str, sources: list[Path], include_dirs: list[Path], extra_flags: list[str] | None = None) -> str:
    with tempfile.TemporaryDirectory(prefix="multilang_cpp_") as td:
        src = Path(td) / "harness.cpp"
        exe = Path(td) / "harness"
        src.write_text(code, encoding="utf-8")
        cmd = [
            "c++", "-std=c++17", "-O1", "-g", "-fsanitize=address,undefined",
            *[f"-I{d}" for d in include_dirs],
            str(src), *[str(s) for s in sources],
            "-o", str(exe),
            *(extra_flags or []),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise AssertionError(f"C++ compile failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        run = subprocess.run([str(exe)], capture_output=True, text=True)
        if run.returncode != 0:
            raise AssertionError(f"C++ run failed (rc={run.returncode}):\nSTDOUT:\n{run.stdout}\nSTDERR:\n{run.stderr}")
        return run.stdout.strip()


class MultiLangNativeRegressionTests(unittest.TestCase):
    def test_libsys4_utf8_detection_accepts_2byte_european_cyrillic_and_rejects_gbk(self):
        harness = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "system4/utfsjis.h"

static bool check(const char *s) {
    return sys4_bytes_look_utf8((const uint8_t *)s, strlen(s));
}

int main(void) {
    // 2-byte UTF-8 accented Latin / European titles
    assert(check("Caf\xc3\xa9") == true);
    assert(check("\xc3\x89" "dition Fran\xc3\xa7" "aise") == true);
    assert(check("Gro\xc3\x9f" "e Stra\xc3\x9f" "e") == true);
    // 2-byte UTF-8 Russian Cyrillic
    assert(check("\xd0\xa0\xd0\xb0\xd0\xbd\xd1\x81 10") == true); // "Ранс 10"
    assert(check("\xd0\x9f\xd1\x80\xd0\xb8\xd0\xb2\xd0\xb5\xd1\x82 \xd0\xbc\xd0\xb8\xd1\x80") == true);
    // 3-byte UTF-8 CJK
    assert(check("\xe4\xb8\xad\xe6\x96\x87") == true);
    // Single GB2312 coincidence bytes that look like 2-byte UTF-8 must NOT falsely trigger
    assert(check("\xd2\xbb") == false); // GB2312 "一"
    assert(check("\xca\xae") == false); // GB2312 "十"
    // Pure ASCII returns false
    assert(check("Rance 10 English") == false);
    // Invalid UTF-8 (CP1252 / GBK / SJIS) returns false
    assert(check("Caf\xe9") == false);
    assert(check("\xc0\xbc\xcb\xb9") == false); // GBK "兰斯"
    assert(check("\x83\x89\x83\x93\x83\x58") == false); // SJIS "ランス"
    puts("OK");
    return 0;
}
"""
        out = compile_and_run(harness, [*LIBSYS4_CORE], ["-lz", "-lm"])
        self.assertEqual(out.strip(), "OK")

    def test_xsystem4_hacks_english_russian_cp1252_and_partial_gbk_detection(self):
        harness = r"""
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "system4.h"
#include "system4/ain.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "xsystem4.h"

struct config config;
int current_ain_version = 14;

void apply_game_specific_hacks(struct ain *ain);
void *message_layout_init_rance03(struct ain *ain) { (void)ain; return NULL; }
void *message_layout_init_rance10(struct ain *ain) { (void)ain; return NULL; }

static void add_msgs(struct ain *ain, const char *txt, int n) {
    int old = ain->nr_messages;
    ain->messages = realloc(ain->messages, sizeof(struct string *) * (old + n));
    for (int i = 0; i < n; i++) {
        ain->messages[old + i] = make_string(txt, strlen(txt));
    }
    ain->nr_messages = old + n;
}

int main(void) {
    // 1. MangaGamer Rance VI (0xC9 -> é inside ASCII: "Rosés") MUST NOT flip to GBK!
    struct ain *mg_r6 = ain_new(4, 0);
    ain_add_library(mg_r6, "Rance6DLL");
    ain_add_function(mg_r6, "GetTextWidth");
    add_msgs(mg_r6, "Ros\xc9s caf\xc9s and heroines in Zeth!", 120);
    memset(&config, 0, sizeof(config));
    config.game_name = strdup("Rance6");
    sys4_set_text_gbk(false);
    apply_game_specific_hacks(mg_r6);
    assert(sys4_text_is_gbk == false);
    free(config.game_name);
    ain_free(mg_r6);

    // 2. Pure-ASCII English Rance 10 MUST NOT flip to GBK even when JP symbols are renamed!
    struct ain *en_r10 = ain_new(14, 0);
    ain_add_library(en_r10, "Rance10");
    add_msgs(en_r10, "Welcome to Rance X English Edition!", 100);
    memset(&config, 0, sizeof(config));
    config.game_name = strdup("Rance 10");
    sys4_set_text_gbk(false);
    apply_game_specific_hacks(en_r10);
    assert(sys4_text_is_gbk == false);
    free(config.game_name);
    ain_free(en_r10);

    // 3. UTF-8 Russian AIN MUST NOT flip to GBK via 0xD0 0xA0..0xBF coincidences!
    struct ain *ru_ain = ain_new(6, 0);
    add_msgs(ru_ain, "\xd0\xa0\xd0\xb0\xd0\xbd\xd1\x81: \xd0\x9f\xd1\x80\xd0\xb8\xd0\xb2\xd0\xb5\xd1\x82 \xd0\xbc\xd0\xb8\xd1\x80, \xd0\xb3\xd0\xb5\xd1\x80\xd0\xbe\xd0\xb9!", 100);
    memset(&config, 0, sizeof(config));
    config.game_name = strdup("Rance RU");
    sys4_set_text_gbk(false);
    apply_game_specific_hacks(ru_ain);
    assert(sys4_text_is_gbk == false);
    free(config.game_name);
    ain_free(ru_ain);

    // 4. Partially translated GBK + SJIS (60% GBK, 40% untranslated SJIS):
    //    MUST detect GBK AND set game_has_mixed_gbk_sjis_text = true!
    struct ain *partial = ain_new(6, 0);
    const char *gbk_line = "\xbf\xaa\xca\xbc\xd3\xce\xcf\xb7\xa1\xa2\xb6\xc1\xc8\xa1\xbd\xf8\xb6\xc8\xa1\xa3";
    const char *sjis_line = "\x82\xa8\x82\xcd\x82\xe6\x82\xa4\x82\xb2\x82\xb4\x82\xa2\x82\xdc\x82\xb7\x81\x42";
    add_msgs(partial, gbk_line, 12);
    add_msgs(partial, sjis_line, 8);
    memset(&config, 0, sizeof(config));
    config.game_name = strdup("PartialGame");
    sys4_set_text_gbk(false);
    apply_game_specific_hacks(partial);
    assert(sys4_text_is_gbk == true);
    assert(game_has_mixed_gbk_sjis_text == true);
    free(config.game_name);
    ain_free(partial);

    // 5. Pure GBK AIN with many GBK/3 kanji (e.g. 欸/無/剣/書/報 in Rance 02/03)
    //    MUST detect GBK and MUST NOT falsely set game_has_mixed_gbk_sjis_text!
    struct ain *gbk_ext = ain_new(6, 0);
    // GBK: "赶紧把聖剣和聖鎧买回来，欸無書報戦闘"
    const char *gbk_ext_line = "\xb8\xcf\xbd\xf4\xb0\xd1\xc2\x7d\x84\x87\xba\xcd\xc2\x7d\xe6\x7a"
                               "\xc2\xf2\xbb\xd8\xc0\xb4\xa3\xac\x9a\x47\x9f\x6f\x95\xf8\x88\xf3\x91\xe9\xea\x4c";
    add_msgs(gbk_ext, gbk_ext_line, 80);
    memset(&config, 0, sizeof(config));
    config.game_name = strdup("Rance03CN");
    sys4_set_text_gbk(false);
    apply_game_specific_hacks(gbk_ext);
    assert(sys4_text_is_gbk == true);
    assert(game_has_mixed_gbk_sjis_text == false);
    free(config.game_name);
    ain_free(gbk_ext);

    // 6. Nearly-100% GBK AIN with tiny (<1%) leftover untranslated SJIS bonus lines
    //    (like Rance 03's 16/56525 staff-room lines) MUST stay pure GBK (mixed = false).
    struct ain *gbk_trace_sjis = ain_new(6, 0);
    add_msgs(gbk_trace_sjis, gbk_line, 600);
    add_msgs(gbk_trace_sjis, sjis_line, 4);
    memset(&config, 0, sizeof(config));
    config.game_name = strdup("Rance03CN");
    sys4_set_text_gbk(false);
    apply_game_specific_hacks(gbk_trace_sjis);
    assert(sys4_text_is_gbk == true);
    assert(game_has_mixed_gbk_sjis_text == false);
    free(config.game_name);
    ain_free(gbk_trace_sjis);

    // 7. Bilingual lines mixing CP932 name ("ランス") + space + GBK ("开始游戏。")
    //    MUST still detect GBK AND enable game_has_mixed_gbk_sjis_text = true!
    struct ain *bilingual = ain_new(6, 0);
    const char *bilingual_line = "\x83\x89\x83\x93\x83\x58 \xbf\xaa\xca\xbc\xd3\xce\xcf\xb7\xa1\xa3";
    add_msgs(bilingual, bilingual_line, 80);
    memset(&config, 0, sizeof(config));
    config.game_name = strdup("BilingualCN");
    sys4_set_text_gbk(false);
    apply_game_specific_hacks(bilingual);
    assert(sys4_text_is_gbk == true);
    assert(game_has_mixed_gbk_sjis_text == true);
    // And mixed display text converts the CP932 name while preserving the GBK text.
    char *bilingual_disp = cjk_mixed_display_to_gbk(bilingual_line, game_has_mixed_gbk_sjis_text);
    assert(bilingual_disp != NULL);
    char *bilingual_utf8 = cjk2utf(bilingual_disp, strlen(bilingual_disp), true);
    assert(bilingual_utf8 != NULL && !strcmp(bilingual_utf8, "\xe3\x83\xa9\xe3\x83\xb3\xe3\x82\xb9 \xe5\xbc\x80\xe5\xa7\x8b\xe6\xb8\xb8\xe6\x88\x8f\xe3\x80\x82"));
    free(bilingual_utf8);
    free(bilingual_disp);
    free(config.game_name);
    ain_free(bilingual);

    // 8. Partially translated AIN whose untranslated CP932 lines mix half-width
    //    katakana with full-width kana (e.g. "ｴﾗｰです": B4 D7 B0 82 C5 82 B7)
    //    MUST preserve the full-width kana evidence and enable mixed mode!
    struct ain *hw_sjis = ain_new(6, 0);
    const char *hw_sjis_line = "\xb4\xd7\xb0\x82\xc5\x82\xb7";
    add_msgs(hw_sjis, gbk_line, 12);
    add_msgs(hw_sjis, hw_sjis_line, 20);
    memset(&config, 0, sizeof(config));
    config.game_name = strdup("HalfWidthPartialCN");
    sys4_set_text_gbk(false);
    apply_game_specific_hacks(hw_sjis);
    assert(sys4_text_is_gbk == true);
    assert(game_has_mixed_gbk_sjis_text == true);
    free(config.game_name);
    ain_free(hw_sjis);

    // 9. Wholly GBK sentences containing kana-shaped traditional Chinese pairs
    //    (e.g. "正在進行準備儀式。" where 備儀 = 82 E4 83 78 looks like CP932 ゆベ)
    //    MUST NOT falsely enable mixed mode!
    struct ain *gbk_trad = ain_new(6, 0);
    // GBK: "正在進行準備儀式。"
    const char *gbk_trad_line = "\xd5\xfd\xd4\xda\xdf\x49\xd0\xd0\x9c\xca\x82\xe4\x83\x78\xca\xbd\xa1\xa3";
    add_msgs(gbk_trad, gbk_trad_line, 40);
    memset(&config, 0, sizeof(config));
    config.game_name = strdup("TradGBK");
    sys4_set_text_gbk(false);
    apply_game_specific_hacks(gbk_trad);
    assert(sys4_text_is_gbk == true);
    assert(game_has_mixed_gbk_sjis_text == false);
    free(config.game_name);
    ain_free(gbk_trad);

    // 10. Japanese format strings with ASCII-separated single-kana clauses
    //     (e.g. "残り：%d / 次へ：%d") MUST combine their kana evidence to enable mixed mode!
    struct ain *sjis_fmt = ain_new(6, 0);
    // CP932: "残り：%d / 次へ：%d"
    const char *sjis_fmt_line = "\x8e\x63\x82\xe8\x81\x46%d / \x8e\x9f\x82\xd6\x81\x46%d";
    add_msgs(sjis_fmt, gbk_line, 12);
    add_msgs(sjis_fmt, sjis_fmt_line, 16);
    memset(&config, 0, sizeof(config));
    config.game_name = strdup("FmtPartialCN");
    sys4_set_text_gbk(false);
    apply_game_specific_hacks(sjis_fmt);
    assert(sys4_text_is_gbk == true);
    assert(game_has_mixed_gbk_sjis_text == true);
    char *fmt_disp = cjk_mixed_display_to_gbk(sjis_fmt_line, game_has_mixed_gbk_sjis_text);
    assert(fmt_disp != NULL);
    char *fmt_utf8 = cjk2utf(fmt_disp, strlen(fmt_disp), true);
    assert(fmt_utf8 != NULL && !strcmp(fmt_utf8, "\xe6\xae\x8b\xe3\x82\x8a\xef\xbc\x9a%d / \xe6\xac\xa1\xe3\x81\xb8\xef\xbc\x9a%d"));
    free(fmt_utf8);
    free(fmt_disp);
    free(config.game_name);
    ain_free(sjis_fmt);

    // 11. Odd half-width katakana prefix followed by high-trail kana + low-trail kana
    //     (e.g. "ﾃｽﾄをオン": C3 BD C4 82 F0 83 49 83 93) MUST NOT split 'オ' (83 49)!
    struct ain *hw_mixed_trail = ain_new(6, 0);
    const char *hw_on_line = "\xc3\xbd\xc4\x82\xf0\x83\x49\x83\x93";
    add_msgs(hw_mixed_trail, gbk_line, 12);
    add_msgs(hw_mixed_trail, hw_on_line, 16);
    add_msgs(hw_mixed_trail, "\x83\x89\x83\x93\x83\x58", 1); // "ランス"
    memset(&config, 0, sizeof(config));
    config.game_name = strdup("HwMixedTrailCN");
    sys4_set_text_gbk(false);
    apply_game_specific_hacks(hw_mixed_trail);
    assert(sys4_text_is_gbk == true);
    assert(game_has_mixed_gbk_sjis_text == true);
    free(config.game_name);
    ain_free(hw_mixed_trail);

    // 12. Bracketed GBK text whose trail byte + ']' looks like CP932 before Chinese text
    //     (e.g. "[初級]开始游戏。": '[' B3 F5 8F E6 ']' + GBK) MUST still score all Chinese
    //     GBK pairs so mixed mode enables when paired with separate CP932 messages!
    struct ain *bracket_gbk = ain_new(6, 0);
    const char *bracket_gbk_line = "[\xb3\xf5\x8f\xe6]\xbf\xaa\xca\xbc\xd3\xce\xcf\xb7\xa1\xa3";
    add_msgs(bracket_gbk, bracket_gbk_line, 12);
    add_msgs(bracket_gbk, "\x83\x89\x83\x93\x83\x58", 11); // "ランス" (33 kana)
    memset(&config, 0, sizeof(config));
    config.game_name = strdup("BracketGbkPartialCN");
    sys4_set_text_gbk(false);
    apply_game_specific_hacks(bracket_gbk);
    assert(sys4_text_is_gbk == true);
    assert(game_has_mixed_gbk_sjis_text == true);
    free(config.game_name);
    ain_free(bracket_gbk);

    puts("OK");
    return 0;
}
"""
        out = compile_and_run(
            harness,
            [ROOT / "src/hacks.c", ROOT / "src/escalayer_reboot_cn_ui.c", *LIBSYS4_CORE],
            ["-lz", "-lm"],
        )
        self.assertEqual(out.strip(), "OK")

    def test_xsystem4_savedata_gbk_bias_and_font_halfwidth(self):
        savedata_src = (ROOT / "src/savedata.c").read_text(encoding="utf-8")
        bstart = savedata_src.index("int save_text_gbk_bias(")
        bend = savedata_src.index("\nstatic ", bstart + 1)
        mstart = savedata_src.index("struct cjk_kanji_pair {")
        helpers_and_bias = savedata_src[mstart:bend]

        font_src = (ROOT / "src/font_freetype.c").read_text(encoding="utf-8")
        fstart = font_src.index("static bool is_half_width(")
        fend = font_src.index("\n}", fstart) + 2
        halfwidth_fn = font_src[fstart:fend]

        harness = f"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "system4.h"
#include "system4/utfsjis.h"

{helpers_and_bias}

{halfwidth_fn}

int main(void) {{
    // MG Rance VI 'Rosés cafés' (0xC9 -> é) must NOT have positive GBK bias!
    assert(save_text_gbk_bias("Ros\\xc9s caf\\xc9s") <= 0);
    // Half-width katakana 'ｱｲ' (0xB1 0xB2) must NOT have positive GBK bias!
    assert(save_text_gbk_bias("\\xb1\\xb2") <= 0);
    // Traditional Chinese GBK-extension string '儲檔' (83 A6 99 6E) must NOT vote -100 Shift-JIS!
    assert(save_text_gbk_bias("\\x83\\xa6\\x99\\x6e") == 0);
    // Japanese Shift-JIS kanji-only save text '山田' (8E 52 93 63) MUST have negative Shift-JIS bias!
    assert(save_text_gbk_bias("\\x8e\\x52\\x93\\x63") < 0);
    // Real GBK Chinese save comment ('存档一：开始') MUST have positive GBK bias!
    assert(save_text_gbk_bias("\\xb4\\xe6\\xb5\\xb5\\xd2\\xbb\\xa3\\xba\\xbf\\xaa\\xca\\xbc") > 0);
    // Real Shift-JIS save comment ('セーブ１') MUST have negative GBK bias!
    assert(save_text_gbk_bias("\\x83\\x5a\\x81\\x5b\\x83\\x75\\x82\\x50") < 0);

    // is_half_width: Latin Extended-A/B, Greek, Cyrillic are half-width; ×/÷ & CJK are full-width
    assert(is_half_width(0x00E9) == true);  // é
    assert(is_half_width(0x010D) == true);  // č (Latin Ext-A)
    assert(is_half_width(0x0152) == true);  // Œ
    assert(is_half_width(0x03B1) == true);  // α (Greek)
    assert(is_half_width(0x0410) == true);  // А (Cyrillic)
    assert(is_half_width(0x044F) == true);  // я (Cyrillic)
    assert(is_half_width(0x00D7) == false); // ×
    assert(is_half_width(0x00F7) == false); // ÷
    assert(is_half_width(0x4E2D) == false); // 中
    puts("OK");
    return 0;
}}
"""
        out = compile_and_run(harness, [*LIBSYS4_CORE], ["-lz", "-lm"])
        self.assertEqual(out.strip(), "OK")

    def test_xsystem35_gbk_detection_utf8_display_width_and_hankaku(self):
        harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "utfsjis.h"
#include "hankaku.h"

void sys_message(const char *format, ...) { (void)format; }
void sys_error(const char *format, ...) { (void)format; abort(); }

int main(void) {
    // 1. UTF-8 Russian and UTF-8 Chinese must NOT trigger cjk_looks_like_gbk()!
    assert(cjk_looks_like_gbk((const uint8_t *)"\xd0\xa0\xd0\xb0\xd0\xbd\xd1\x81 10") == false);
    assert(cjk_looks_like_gbk((const uint8_t *)"\xe5\xbc\x80\xe5\xa7\x8b\xe6\xb8\xb8\xe6\x88\x8f") == false);
    // 2. Single CP1252 ellipsis 'Wait…really?' (0x85), short 'ｱｲ', or full half-width Japanese 'ｹﾞｰﾑｽﾀｰﾄ' must NOT trigger GBK!
    assert(cjk_looks_like_gbk((const uint8_t *)"Wait\x85really?") == false);
    assert(cjk_looks_like_gbk((const uint8_t *)"\xb1\xb2") == false);
    assert(cjk_looks_like_gbk((const uint8_t *)"\xb9\xde\xb0\xd1\xbd\xc0\xb0\xc4") == false);
    assert(cjk_looks_like_gbk((const uint8_t *)"\xb1\xb2\xb3\xb4\xb5\xb6\xb7\xb8") == false);
    // 3. Real GBK sentences (including '开始冒险。' where '冒' = C3 B0) MUST trigger cjk_looks_like_gbk()!
    assert(cjk_looks_like_gbk((const uint8_t *)"\xbf\xaa\xca\xbc\xd3\xce\xcf\xb7\xa1\xa3") == true);
    assert(cjk_looks_like_gbk((const uint8_t *)"\xbf\xaa\xca\xbc\xc3\xb0\xcf\xd5\xa1\xa3") == true);

    // 4. UTF-8 mode display width & hankaku/zenkaku detection
    assert(cjk_display_width("Caf\xc3\xa9", UTF8) == 4);
    assert(cjk_has_hankaku((const uint8_t *)"Caf\xc3\xa9", UTF8) == true);
    assert(cjk_has_zenkaku((const uint8_t *)"Caf\xc3\xa9", UTF8) == false);
    // "Ранс" (4 Cyrillic chars) = 4 columns
    assert(cjk_display_width("\xd0\xa0\xd0\xb0\xd0\xbd\xd1\x81", UTF8) == 4);
    assert(cjk_has_hankaku((const uint8_t *)"\xd0\xa0\xd0\xb0\xd0\xbd\xd1\x81", UTF8) == true);
    assert(cjk_has_zenkaku((const uint8_t *)"\xd0\xa0\xd0\xb0\xd0\xbd\xd1\x81", UTF8) == false);
    // Half-width katakana in UTF-8 "ｱｲ" (EF BD B1 EF BD B2) = 2 columns
    assert(cjk_display_width("\xef\xbd\xb1\xef\xbd\xb2", UTF8) == 2);
    assert(cjk_has_hankaku((const uint8_t *)"\xef\xbd\xb1\xef\xbd\xb2", UTF8) == true);
    assert(cjk_has_zenkaku((const uint8_t *)"\xef\xbd\xb1\xef\xbd\xb2", UTF8) == false);
    // Full-width CJK "中文" = 4 columns, zenkaku=true, hankaku=false
    assert(cjk_display_width("\xe4\xb8\xad\xe6\x96\x87", UTF8) == 4);
    assert(cjk_has_zenkaku((const uint8_t *)"\xe4\xb8\xad\xe6\x96\x87", UTF8) == true);
    assert(cjk_has_hankaku((const uint8_t *)"\xe4\xb8\xad\xe6\x96\x87", UTF8) == false);

    // 5. GBK zen2han conversion (GBK full-width 'Ａ' = A3 C1, '１' = A3 B1, '　' = A1 A1)
    uint8_t *han = zen2han((const uint8_t *)"\xa3\xc1\xa3\xb1\xa1\xa1\xbf\xaa", GBK);
    assert(strcmp((const char *)han, "A1 \xbf\xaa") == 0);
    free(han);

    puts("OK");
    return 0;
}
"""
        out = _compile_and_run_c(
            harness,
            [XSYS35_SRC / "utfsjis.c", XSYS35_SRC / "hankaku.c"],
            [XSYS35_SRC, Path("/root/Rance10_CN/host-build/xsystem35")],
        )
        self.assertEqual(out, "OK")

    def test_system3_safe_mblen_lf_ag00_case_insensitive_bom_ini_and_tilde(self):
        if not (SYS3_BUILD.is_dir() and SYS3_UPSTREAM.is_dir()):
            self.skipTest("host-build/system3 not available")
        harness = r"""
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <string>
#include <vector>
#include "config.h"
#include "encoding.h"
#include "fileio.h"
#include "game_id.h"
#include "scenario.h"

[[noreturn]] void sys_error(const char *format, ...) {
    fprintf(stderr, "sys_error: %s\n", format);
    abort();
}
void sys_warning(const char *format, ...) { (void)format; }

// Minimal Dri mock that serves one scenario page from memory
#include "dri.h"
void Dri::open(const char *file_name) { (void)file_name; }
std::vector<uint8_t> g_test_page;
std::vector<uint8_t> Dri::load(int page) {
    return (page == 1) ? g_test_page : std::vector<uint8_t>();
}

static void write_forged_crc256(const char *path, uint32_t target_crc) {
    uint32_t table[256];
    for (int i = 0; i < 256; i++) {
        uint32_t c = (uint32_t)i;
        for (int j = 0; j < 8; j++)
            c = (c & 1) ? ((c >> 1) ^ 0xedb88320u) : (c >> 1);
        table[i] = c;
    }
    uint8_t buf[256] = {0};
    // Reverse-step CRC from target_crc back 4 bytes so final 256-byte CRC == target_crc
    uint32_t crc = ~target_crc;
    uint8_t tail[4];
    for (int pos = 3; pos >= 0; pos--) {
        uint32_t top = crc >> 24;
        int idx = -1;
        for (int i = 0; i < 256; i++) {
            if ((table[i] >> 24) == top) { idx = i; break; }
        }
        assert(idx >= 0);
        uint32_t prev_crc = (crc ^ table[idx]) << 8;
        // We compute forward after setting bytes below
        tail[pos] = (uint8_t)idx;
        crc = prev_crc;
    }
    uint32_t fwd = ~0u;
    for (int i = 0; i < 252; i++)
        fwd = table[(fwd ^ buf[i]) & 0xff] ^ (fwd >> 8);
    // Adjust tail using linear CRC property: solve 4 bytes from fwd to ~target_crc
    uint32_t want = ~target_crc;
    uint8_t idx_bytes[4];
    for (int pos = 3; pos >= 0; pos--) {
        uint32_t top = want >> 24;
        int idx = -1;
        for (int i = 0; i < 256; i++) {
            if ((table[i] >> 24) == top) { idx = i; break; }
        }
        assert(idx >= 0);
        idx_bytes[pos] = (uint8_t)idx;
        want = (want ^ table[idx]) << 8;
    }
    for (int pos = 0; pos < 4; pos++) {
        uint8_t b = (uint8_t)((fwd & 0xff) ^ idx_bytes[pos]);
        buf[252 + pos] = b;
        fwd = table[(fwd ^ b) & 0xff] ^ (fwd >> 8);
    }
    assert(~fwd == target_crc);
    FILE *fp = fopen(path, "wb");
    assert(fp != NULL);
    assert(fwrite(buf, 1, 256, fp) == 256);
    fclose(fp);
}

int main() {
    auto utf8 = Encoding::create("UTF-8");
    auto sjis = Encoding::create("Shift_JIS");

    // 1. Partial UTF-8 scenario with untranslated Shift-JIS bytes before closing '\'' terminator:
    //    safe_mblen MUST NOT eat the closing '\''!
    g_test_page = { 2, 0, '\'', 0x82, 0xbb, 0x82, 0xa4, 0xc4, '\'', 'R' };
    Scenario sco;
    sco.open("ADISK.DAT");
    sco.page_jump(0, 2);
    assert(sco.getd_checked() == '\'');
    std::string got = sco.get_syseng_string_dynamic(utf8.get(), '\'');
    assert(got.size() == 5);
    assert(sco.getd_checked() == 'R');

    // 2. Shift-JIS scenario with stray UTF-8 curly apostrophe (E2 80 99) before closing '\'':
    //    safe_mblen MUST NOT eat closing '\'' (0x27 < 0x40)!
    g_test_page = { 2, 0, '\'', 'H', 'i', 0xe2, 0x80, 0x99, '\'', 'A' };
    Scenario sco2;
    sco2.open("ADISK.DAT");
    sco2.page_jump(0, 2);
    assert(sco2.getd_checked() == '\'');
    std::string got2 = sco2.get_syseng_string_dynamic(sjis.get(), '\'');
    assert(got2.size() == 5);
    assert(sco2.getd_checked() == 'A');

    // 3. SjisEncoding::toUtf8 never embeds NUL on unmapped pair and preserves ASCII after lone lead byte
    std::string unmapped("\x85\x40" "OK", 4);
    std::string u1 = sjis->toUtf8(unmapped);
    assert(u1.find('\0') == std::string::npos);
    assert(u1.size() >= 3 && u1.substr(u1.size() - 2) == "OK");
    std::string lone_before_quote("\x82'hi'", 5);
    assert(sjis->toUtf8(lone_before_quote) == "?'hi'");

    // 4. Case-insensitive SYSTEM3.INI with UTF-8 BOM + inline comment on game + LF-only AG00.DAT
    char tmpdir[] = "/tmp/sys3_multilang_XXXXXX";
    assert(mkdtemp(tmpdir) != NULL);
    assert(chdir(tmpdir) == 0);

    FILE *ini = fopen("SYSTEM3.INI", "wb");
    assert(ini != NULL);
    const char *ini_data = "\xef\xbb\xbf[config]\ngame = little_vampire_eng ; English v2.0\nencoding = utf-8 # force utf8\nfontfile = Missing.ttf\n";
    fwrite(ini_data, 1, strlen(ini_data), ini);
    fclose(ini);

    char arg0[] = "system3";
    char *argv[] = { arg0 };
    Config cfg(1, argv);
    assert(cfg.game_id == "little_vampire_eng");
    assert(cfg.encoding == "utf-8");
    assert(cfg.font_file == "Missing.ttf");
    GameId gid_ini(cfg);
    assert(gid_ini.game == GameId::LITTLE_VAMPIRE);
    assert(gid_ini.language == ENGLISH);

    // 5. Auto-detect GDISK.DAT (Rance 2 Hint) and AGAME.DAT (Prostudent G Omake) without system3.ini
    unlink("SYSTEM3.INI");
    write_forged_crc256("GDISK.DAT", 0x2a85e5fau);
    Config cfg_gdisk(1, argv);
    GameId gid_gdisk(cfg_gdisk);
    assert(gid_gdisk.game == GameId::RANCE2_HINT);
    unlink("GDISK.DAT");

    write_forged_crc256("AGAME.DAT", 0x8ba18bffu);
    Config cfg_agame(1, argv);
    GameId gid_agame(cfg_agame);
    assert(gid_agame.game == GameId::PROG_OMAKE);
    unlink("AGAME.DAT");

    FILE *ag = fopen("AG00.DAT", "wb");
    assert(ag != NULL);
    const char *ag_data = "0,2,2,0\nLook\nTalk\nDoor\nKey\n";
    fwrite(ag_data, 1, strlen(ag_data), ag);
    fclose(ag);

    auto fio = FILEIO::open("AG00.DAT", FILEIO_READ_BINARY);
    assert(fio != nullptr);
    assert(fio->gets() == "0,2,2,0");
    assert(fio->gets() == "Look");
    assert(fio->gets() == "Talk");
    assert(fio->gets() == "Door");
    assert(fio->gets() == "Key");
    fio.reset();

    unlink("AG00.DAT");
    assert(chdir("/tmp") == 0);
    rmdir(tmpdir);

    puts("OK");
    return 0;
}
"""
        out = _compile_and_run_cpp(
            harness,
            [SYS3_BUILD / "config.cpp", SYS3_BUILD / "fileio.cpp", SYS3_BUILD / "encoding.cpp", SYS3_BUILD / "scenario.cpp", SYS3_BUILD / "game_id.cpp"],
            [SYS3_BUILD, SYS3_UPSTREAM, SYS3_UPSTREAM / "sys"],
            _pkg_flags("sdl2", "--cflags") + _pkg_flags("sdl2", "--libs"),
        )
        self.assertEqual(out, "OK")

    def test_libsys4_ini_unquoted_codename_and_long_string_bounds(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            tab_c = tdp / "ini_parser.tab.c"
            tab_h = tdp / "ini_parser.tab.h"
            lex_c = tdp / "ini_lexer.yy.c"
            subprocess.run(
                ["bison", str(LIBSYS4_SRC / "ini_parser.y"), f"--defines={tab_h}", f"--output={tab_c}"],
                check=True, capture_output=True,
            )
            subprocess.run(
                ["flex", "-o", str(lex_c), str(LIBSYS4_SRC / "ini_lexer.l")],
                check=True, capture_output=True,
            )
            ini_file = tdp / "Custom.ini"
            long_val = "A" * 70000
            ini_file.write_text(
                f'codename = Data\\Rance10_EN.ain ; English, v2\n'
                f'ViewWidth = 1280 ; width, in pixels\n'
                f'ViewHeight = 720 // height, in pixels\n'
                f'UseJoypad = true\n'
                f'LongKey = "{long_val}"\n',
                encoding="utf-8",
            )
            harness = f"""
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include "system4/ini.h"
#include "system4/string.h"

int main(void) {{
    int n = 0;
    struct ini_entry *entries = ini_parse("{ini_file.as_posix()}", &n);
    assert(entries != NULL && n == 5);
    assert(strcasecmp(entries[0].name->text, "CodeName") == 0);
    assert(entries[0].value.type == INI_STRING);
    assert(strcmp(entries[0].value.s->text, "Data\\\\Rance10_EN.ain") == 0);
    assert(entries[1].value.type == INI_INTEGER && entries[1].value.i == 1280);
    assert(entries[2].value.type == INI_INTEGER && entries[2].value.i == 720);
    assert(entries[3].value.type == INI_BOOLEAN && entries[3].value.i == 1);
    assert(entries[4].value.type == INI_STRING && entries[4].value.s->size == 65535);
    for (int i = 0; i < n; i++) ini_free_entry(&entries[i]);
    free(entries);
    puts("OK");
    return 0;
}}
"""
            out = _compile_and_run_c(
                harness,
                [LIBSYS4_SRC / "ini.c", tab_c, lex_c, *LIBSYS4_CORE],
                [tdp, LIBSYS4_SRC, ROOT / "include", ROOT / "subprojects/libsys4/include", Path("/root/Rance10_CN/host-build/xsystem4")],
                ["-lz", "-lm"],
            )
            self.assertEqual(out, "OK")


if __name__ == "__main__":
    unittest.main()
