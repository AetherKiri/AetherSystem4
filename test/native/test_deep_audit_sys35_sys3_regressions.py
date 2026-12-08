#!/usr/bin/env python3
"""Native ASan/UBSan regression tests for xsystem35 and Legacy system3 deep-audit fixes.

Run:
    python3 -B -m unittest xsystem4/test/native/test_deep_audit_sys35_sys3_regressions.py
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
XSYS35_ROOT = REPO_ROOT / "xsystem35"
XSYS35_SRC = XSYS35_ROOT / "src"
XSYS35_MOD = XSYS35_ROOT / "modules"
SYS3_CMAKE_DIR = REPO_ROOT / "cmake" / "system3"

_PORTABLE_XSYS35_CONFIG_H = """\
#define PACKAGE "xsystem35"
#define VERSION "2.20.0"
#define XSYSTEM35_SDL_VERSION 2
#define DEFAULT_PLAYLIST_PATH "playlist.txt"
#define HAVE_GETLOGIN 1
#define HAVE_MMAP 1
#define HAVE_SIGACTION 1
#define DEFAULT_GOTHIC_TTF "MTLc3m.ttf"
#define DEFAULT_MINCHO_TTF "mincho.ttf"
"""


def _resolve_xsystem35_build_dir() -> Path | None:
    if "XSYSTEM35_BUILD_DIR" in os.environ:
        raw = os.environ["XSYSTEM35_BUILD_DIR"].strip()
        if not raw:
            return None
        cand = Path(raw)
        return cand if (cand / "config.h").is_file() else None
    sibling = REPO_ROOT.parent / "host-build" / "xsystem35"
    return sibling if (sibling / "config.h").is_file() else None


def _resolve_system3_build_dir() -> Path | None:
    if "SYSTEM3_BUILD_DIR" in os.environ:
        raw = os.environ["SYSTEM3_BUILD_DIR"].strip()
        if not raw:
            return None
        cand = Path(raw)
        return cand if cand.is_dir() else None
    sibling = REPO_ROOT.parent / "host-build" / "system3"
    return sibling if sibling.is_dir() else None


def _resolve_system3_upstream_src(sys3_build: Path | None) -> Path | None:
    if sys3_build is None:
        return None
    deps_src = sys3_build / "_deps" / "system3_source-src" / "src"
    if deps_src.is_dir():
        return deps_src
    return None


def _get_xsystem35_config_h_text() -> str:
    build_dir = _resolve_xsystem35_build_dir()
    if build_dir is not None and (build_dir / "config.h").is_file():
        return (build_dir / "config.h").read_text(encoding="utf-8")
    return _PORTABLE_XSYS35_CONFIG_H


def _pkg_flags(pkg: str, flag: str) -> list[str]:
    out = subprocess.check_output(["pkg-config", flag, pkg], text=True).strip()
    return out.split() if out else []


def _compile_and_run_c(
    harness_code: str,
    sources: list[Path],
    extra_includes: list[Path] | None = None,
    extra_cflags: list[str] | None = None,
    extra_ldflags: list[str] | None = None,
    sanitizers: bool = True,
) -> str:
    with tempfile.TemporaryDirectory(prefix="deep_audit_c_") as tmp:
        tmp_path = Path(tmp)
        (tmp_path / "config.h").write_text(_get_xsystem35_config_h_text(), encoding="utf-8")
        harness = tmp_path / "harness.c"
        harness.write_text(harness_code, encoding="utf-8")
        binary = tmp_path / "test_bin"
        cmd = [
            "gcc", "-std=gnu99", "-g", "-O1", "-Wno-pointer-sign",
            f"-I{tmp_path}", f"-I{XSYS35_SRC}", f"-I{XSYS35_MOD}", f"-I{XSYS35_MOD / 'lib'}",
        ]
        if sanitizers:
            cmd += ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
        for inc in (extra_includes or []):
            cmd.append(f"-I{inc}")
        cmd += (extra_cflags or [])
        cmd += [str(harness)] + [str(s) for s in sources]
        cmd += ["-o", str(binary)] + (extra_ldflags or []) + ["-lm"]
        comp = subprocess.run(cmd, capture_output=True, text=True)
        if comp.returncode != 0:
            raise AssertionError(f"C compile failed:\nCMD: {' '.join(cmd)}\nSTDERR:\n{comp.stderr}")
        env = dict(os.environ)
        env["ASAN_OPTIONS"] = "detect_leaks=0:abort_on_error=1"
        env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
        env["SDL_VIDEODRIVER"] = "dummy"
        env["SDL_AUDIODRIVER"] = "dummy"
        run = subprocess.run([str(binary)], capture_output=True, text=True, env=env, timeout=30)
        if run.returncode != 0:
            raise AssertionError(
                f"C test failed (rc={run.returncode}):\nSTDOUT:\n{run.stdout}\nSTDERR:\n{run.stderr}"
            )
        return run.stdout.strip()


def _compile_and_run_cpp(
    harness_code: str,
    sources: list[Path],
    includes: list[Path],
    extra_cflags: list[str] | None = None,
    extra_ldflags: list[str] | None = None,
    sanitizers: bool = True,
) -> str:
    with tempfile.TemporaryDirectory(prefix="deep_audit_cpp_") as tmp:
        tmp_path = Path(tmp)
        harness = tmp_path / "harness.cpp"
        harness.write_text(harness_code, encoding="utf-8")
        binary = tmp_path / "test_bin"
        cmd = ["g++", "-std=c++17", "-g", "-O1", "-UNDEBUG"]
        if sanitizers:
            cmd += ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
        for inc in includes:
            cmd.append(f"-I{inc}")
        cmd += (extra_cflags or [])
        cmd += [str(harness)] + [str(s) for s in sources]
        cmd += ["-o", str(binary)] + (extra_ldflags or [])
        comp = subprocess.run(cmd, capture_output=True, text=True)
        if comp.returncode != 0:
            raise AssertionError(f"C++ compile failed:\nCMD: {' '.join(cmd)}\nSTDERR:\n{comp.stderr}")
        env = dict(os.environ)
        env["ASAN_OPTIONS"] = "detect_leaks=0:abort_on_error=1"
        env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
        env["SDL_VIDEODRIVER"] = "dummy"
        env["SDL_AUDIODRIVER"] = "dummy"
        run = subprocess.run([str(binary)], capture_output=True, text=True, env=env, timeout=30)
        if run.returncode != 0:
            raise AssertionError(
                f"C++ test failed (rc={run.returncode}):\nSTDOUT:\n{run.stdout}\nSTDERR:\n{run.stderr}"
            )
        return run.stdout.strip()


class DeepAuditSystem3Regressions(unittest.TestCase):
    """Legacy system3 P0/P1/P2 deep-audit regressions."""

    def _require_sys3_build(self) -> tuple[Path, Path]:
        sys3_build = _resolve_system3_build_dir()
        sys3_up = _resolve_system3_upstream_src(sys3_build)
        if sys3_build is None or sys3_up is None:
            self.skipTest("SYSTEM3_BUILD_DIR with fetched system3_source-src not available")
        return sys3_build, sys3_up

    def test_01_mako_ymfm_generate_batching_20000_samples_asan_asserts(self):
        """P0: MakoYmfm::Generate must never overshoot opna_pos > output_pos or index batch[255]."""
        sys3_build, sys3_up = self._require_sys3_build()
        ymfm_src = sys3_build / "_deps" / "ymfm-src" / "src"
        if not ymfm_src.is_dir():
            self.skipTest("ymfm-src not found")

        harness = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <vector>
#include "fm/mako_ymfm.h"

void sys_warning(const char*, ...) {}

// Minimal valid MakoFM sequence that sets a tone on ch0 and plays sustained notes.
static std::vector<uint8_t> make_test_mako_song() {
    std::vector<uint8_t> d(256, 0);
    // tone_offset = 0x80, ver = 2
    d[0] = 0x80; d[1] = 0x00;
    d[2] = 0x02; d[3] = 0x00;
    // ch0 part_offset = 0x40 (rest disabled)
    d[4] = 0x40; d[5] = 0x00;
    // part table at 0x40: block0 = 0x50, loop back to index 0 (0xff00)
    d[0x40] = 0x50; d[0x41] = 0x00;
    d[0x42] = 0x00; d[0x43] = 0xff;
    // sequence at 0x50: set tempo 120 (0xf2, 120), set vol 120 (0xf9, 120),
    // note c length 64, note e length 64, block end 0xff
    size_t p = 0x50;
    d[p++] = 0xf2; d[p++] = 120;
    d[p++] = 0xf9; d[p++] = 120;
    d[p++] = 0x01; d[p++] = 64;
    d[p++] = 0x05; d[p++] = 64;
    d[p++] = 0xff;
    return d;
}

int main() {
    const int rates[] = { 44100, 48000, 22050 };
    const int chunks[] = { 1, 17, 50, 51, 63, 64, 65, 127, 128, 257, 1024, 4096 };
    for (int rate : rates) {
        MakoYmfm fm(rate, make_test_mako_song());
        std::vector<int16_t> buf(4096 * 2, 0);
        int total = 0;
        int idx = 0;
        while (total < 20000) {
            int n = chunks[idx++ % (sizeof(chunks) / sizeof(chunks[0]))];
            fm.Process(buf.data(), n);
            total += n;
        }
    }
    puts("OK");
    return 0;
}
"""
        out = _compile_and_run_cpp(
            harness,
            [
                sys3_build / "fm" / "mako_ymfm.cpp",
                sys3_build / "fm" / "makofm.cpp",
                ymfm_src / "ymfm_opn.cpp",
                ymfm_src / "ymfm_adpcm.cpp",
                ymfm_src / "ymfm_ssg.cpp",
            ],
            [sys3_build, sys3_up, ymfm_src],
        )
        self.assertEqual(out, "OK")

    def test_02_makofm_0xe1_clamp_hwlfo_vlfo_vlfop(self):
        """P1: MakoFM 0xe1 signed clamp (no fadeout wrap to 127), ExecHWLFO 0x22, ExecVLFO, ExecVLFOp."""
        sys3_build, sys3_up = self._require_sys3_build()
        harness = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <utility>
#include <vector>
#include "fm/makofm.h"

void sys_warning(const char*, ...) {}

class ProbeMakoFM : public MakoFM {
public:
    using MakoFM::MakoFM;
    std::vector<std::pair<uint8_t, uint8_t>> writes;
    std::vector<std::pair<uint8_t, uint8_t>> psg_writes;
protected:
    void SetReg(RegType type, uint8_t addr, uint8_t val) override {
        if (type == OPNA_MASTER && addr < 0x10) {
            psg_writes.push_back({addr, val});
        } else {
            writes.push_back({addr, val});
        }
    }
};

static std::vector<uint8_t> build_song(const std::vector<uint8_t>& ch0_seq, const std::vector<uint8_t>& ch3_seq = {}) {
    std::vector<uint8_t> d(512, 0);
    d[0] = 0x00; d[1] = 0x01; // tone_offset = 0x100
    d[2] = 0x02; d[3] = 0x00; // ver = 2
    // ch0 part_offset = 0x40
    d[4] = 0x40; d[5] = 0x00;
    d[0x40] = 0x60; d[0x41] = 0x00;
    d[0x42] = 0x00; d[0x43] = 0xff;
    for (size_t i = 0; i < ch0_seq.size(); i++) d[0x60 + i] = ch0_seq[i];
    if (!ch3_seq.empty()) {
        // ch3 (PSG) part_offset = 0x48, seq = 0xb0
        d[4 + 3 * 4] = 0x48; d[5 + 3 * 4] = 0x00;
        d[0x48] = 0xb0; d[0x49] = 0x00;
        d[0x4a] = 0x00; d[0x4b] = 0xff;
        for (size_t i = 0; i < ch3_seq.size(); i++) d[0xb0 + i] = ch3_seq[i];
    }
    return d;
}

int main() {
    // 1. Test 0xe1 negative fadeout clamping (vol=10 + (-20) -> 0 -> TL=127, NOT vol=127 -> TL=0!)
    //    and 0xe4 HW_LFO (writes reg 0x22 = 0x05 | 0x08 = 0x0d, never asserts!)
    {
        std::vector<uint8_t> seq = {
            0xf9, 10,                   // abs vol = 10
            0xe1, static_cast<uint8_t>(-20), // rel vol -20 -> MUST clamp to 0 (TL=127)
            0xe4, 0x05, 0x02, 0x01,     // HW_LFO: hwlfo = 0x05|8 = 0x0d, pms=2, ams=1
            0x01, 4,                    // note
            0xe1, 127,                  // rel vol +127 -> 127 (TL=0)
            0xe1, 50,                   // rel vol +50 -> clamps at 127 (TL=0)
            0x01, 4,
            0xff
        };
        ProbeMakoFM fm(build_song(seq));
        fm.MainLoop();
        bool saw_hwlfo = false;
        bool saw_tl_127 = false;
        for (auto& w : fm.writes) {
            if (w.first == 0x22 && w.second == 0x0d) saw_hwlfo = true;
            if (w.first == 0x4c && w.second == 127) saw_tl_127 = true;
        }
        assert(saw_hwlfo);
        assert(saw_tl_127);
    }

    // 2. Test ExecVLFO on FM channel (0xe8 = Vol LFO): delay=0, counter=0, value=2, max=4, fm_delay=0
    //    Must accumulate sw_lfo_val: 2 -> 4 (hit max, negate) -> 2 -> 0 -> -2 -> -4 (hit -max, clear direction) -> -2!
    {
        std::vector<uint8_t> seq = {
            0xf9, 100,                  // vol = 100
            0xe8,                       // Vol LFO: 5 uint16 LE args
            0, 0,                       // delay = 0
            0, 0,                       // counter = 0
            2, 0,                       // value = 2
            4, 0,                       // max = 4
            0, 0,                       // fm_delay = 0
            0x01, 20,                   // sustained note across many MainLoop ticks
            0xff
        };
        ProbeMakoFM fm(build_song(seq));
        std::vector<uint8_t> tl_vals;
        for (int t = 0; t < 10; t++) {
            fm.writes.clear();
            fm.MainLoop();
            for (auto& w : fm.writes) {
                if (w.first == 0x4c) tl_vals.push_back(w.second);
            }
        }
        // Must oscillate both below and above baseline TL (127 - 100 = 27), i.e., 25, 23, 25, 27, 29, 31...
        bool saw_below = false, saw_above = false;
        for (uint8_t v : tl_vals) {
            if (v < 27) saw_below = true;
            if (v > 27) saw_above = true;
        }
        assert(saw_below && saw_above);
    }

    // 3. Test ExecVLFOp on PSG ch3: vlfo_counter counts down to 0 and transitions mode1 -> mode2!
    //    delay=0x4000 (instant attack), counter=2 (3 ticks in mode1), value=0x1000 (fast mode2 decay),
    //    max=0x0100 (release), fm_delay=0x0040 (slow mode1 decay).
    {
        std::vector<uint8_t> psg_seq = {
            0xf9, 127,
            0xe8,
            0x00, 0x40, // delay = 0x4000
            0x02, 0x00, // counter = 2
            0x00, 0x10, // value (mode2 decay) = 0x1000
            0x00, 0x01, // max (release) = 0x0100
            0x40, 0x00, // fm_delay (mode1 decay) = 0x0040
            0x01, 40,
            0xff
        };
        ProbeMakoFM fm(build_song({0x00, 40, 0xff}, psg_seq));
        uint8_t min_psg_vol = 255;
        for (int t = 0; t < 10; t++) {
            fm.psg_writes.clear();
            fm.MainLoop();
            for (auto& w : fm.psg_writes) {
                if (w.first == 8 && w.second < min_psg_vol) min_psg_vol = w.second;
            }
        }
        // If vlfo_counter didn't decrement, mode1 (0x0040/tick) would keep PSG vol >= 14 after 10 ticks!
        // With the fix, mode2 (0x1000/tick) drops PSG vol down to <= 3 within 8 ticks.
        assert(min_psg_vol <= 3);
    }

    puts("OK");
    return 0;
}
"""
        out = _compile_and_run_cpp(
            harness,
            [sys3_build / "fm" / "makofm.cpp"],
            [sys3_build, sys3_up],
        )
        self.assertEqual(out, "OK")

    def test_03_scenario_open_preserves_active_page_and_clears_cache(self):
        """P0: Scenario::open() preserves currently executing page via old_page_ and clears pages_."""
        sys3_build, sys3_up = self._require_sys3_build()
        harness = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <vector>
#include "scenario.h"
#include "fileio.h"

void sys_error(const char* format, ...) { abort(); }
void sys_warning(const char* format, ...) {}
SDL_RWops* open_resource(const char*, const char*) { return nullptr; }

static void write_dri(const char* path, uint8_t fill_byte) {
    // Minimal DRI archive:
    // Sector 0 (0x000..0x0ff): header [link_sector=2, data_sector=3] + sector table for disk 1:
    //   Wait: Dri::open reads link_sector, data_sector from offset 0.
    //   Link table at (link_sector - 1) * 256 = 0x100: 256 bytes.
    //   Entry for page 1 (offset 0): disk_index=1, link_index=2.
    //   Disk 1 sector table at link_index * 2 = 4: [start_sector=3, end_sector=4].
    //   Data at (start_sector - 1) * 256 = 0x200: 256 bytes filled with fill_byte.
    std::vector<uint8_t> img(3 * 256, 0);
    // Header words at offset 0: link_sector = 2, data_sector = 3
    img[0] = 2; img[1] = 0;
    img[2] = 3; img[3] = 0;
    // Disk 1 sector table at link_index=2 -> offset 4: start_sector=3, end_sector=4
    img[4] = 3; img[5] = 0;
    img[6] = 4; img[7] = 0;
    // Link table at sector 2 (offset 256): page 1 -> disk=1, link_index=2
    img[256] = 1;
    img[257] = 2;
    // Page 1 data at sector 3 (offset 512): default_addr = 0x0002, followed by fill_byte
    img[512] = 2; img[513] = 0;
    for (int i = 2; i < 256; i++) img[512 + i] = fill_byte;

    FILE* fp = fopen(path, "wb");
    assert(fp != nullptr);
    assert(fwrite(img.data(), 1, img.size(), fp) == img.size());
    fclose(fp);
}

int main() {
    char tmpdir[] = "/tmp/sys3_sco_open_XXXXXX";
    assert(mkdtemp(tmpdir) != nullptr);
    assert(chdir(tmpdir) == 0);

    write_dri("ADISK1.DAT", 0xAA);
    write_dri("ADISK2.DAT", 0xBB);

    Scenario sco;
    sco.open("ADISK1.DAT");
    assert(sco.loaded());
    sco.page_jump(0, 2);
    assert(sco.getd() == 0xAA);

    // Switch to ADISK2.DAT while still executing page 0 of ADISK1.DAT
    sco.open("ADISK2.DAT");
    // Reading next bytes from current page MUST still read from preserved old_page_ (0xAA), zero UAF!
    assert(sco.getd() == 0xAA);
    assert(sco.getd() == 0xAA);

    // Even a second open() before page_jump must keep old_page_ alive
    sco.open("ADISK2.DAT");
    assert(sco.getd() == 0xAA);

    // Now jump to page 0 of ADISK2.DAT -> MUST load 0xBB, NOT stale cached 0xAA!
    sco.page_jump(0, 2);
    assert(sco.getd() == 0xBB);

    unlink("ADISK1.DAT");
    unlink("ADISK2.DAT");
    rmdir(tmpdir);
    puts("OK");
    return 0;
}
"""
        out = _compile_and_run_cpp(
            harness,
            [
                sys3_build / "scenario.cpp",
                sys3_build / "dri.cpp",
                sys3_build / "fileio.cpp",
                sys3_build / "encoding.cpp",
            ],
            [sys3_build, sys3_up, sys3_up / "sys"],
            extra_cflags=["-fno-rtti", *_pkg_flags("sdl2", "--cflags")],
            extra_ldflags=_pkg_flags("sdl2", "--libs"),
        )
        self.assertEqual(out, "OK")

    def test_04_nact_input_phantom_clicks_and_pointer_flag(self):
        """P0/P1: Multi-finger release fires zero phantom clicks & system3_last_key_from_pointer works."""
        sys3_build, sys3_up = self._require_sys3_build()
        nact_input_code = (sys3_build / "nact_input.cpp").read_text(encoding="utf-8")
        # Strip standard SDL/nact includes so we can run against deterministic mock SDL
        nact_input_code = nact_input_code.replace('#include <SDL_syswm.h>', '')
        nact_input_code = nact_input_code.replace('#include "nact.h"', '')
        nact_input_code = nact_input_code.replace('#include "ags.h"', '')
        nact_input_code = nact_input_code.replace('#include "texthook.h"', '')
        nact_input_code = nact_input_code.replace('#include "debugger/debugger.h"', '')

        harness = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <deque>
#include <vector>
#include <SDL.h>

typedef uint8_t uint8;
static Uint32 g_ticks = 1000;
static Uint8 g_keys[SDL_NUM_SCANCODES] = {};
static Uint32 g_mouse_mask = 0;
static std::deque<SDL_Event> g_events;
static std::vector<SDL_Finger> g_live_fingers;

#define SDL_GetTicks() (g_ticks)
#define SDL_PollEvent(ev) ([&](SDL_Event* out) -> int { \
    if (g_events.empty()) return 0; \
    *out = g_events.front(); g_events.pop_front(); return 1; \
}(ev))
#define SDL_WaitEvent(ev) SDL_PollEvent(ev)
#define SDL_GetKeyboardState(n) (g_keys)
#define SDL_GetMouseState(x, y) (g_mouse_mask)
#define SDL_GetNumTouchFingers(tid) (static_cast<int>(g_live_fingers.size()))
#define SDL_GetTouchFinger(tid, idx) ((idx) >= 0 && (idx) < (int)g_live_fingers.size() ? &g_live_fingers[idx] : nullptr)
#define SDL_WarpMouseInWindow(w, x, y) ((void)0)
#define SDL_ShowMessageBox(d, b) (*(b) = 0, 0)
#define SDL_RenderFlush(r) (0)
#define SDL_GameControllerGetButton(c, b) (0)
#define SDL_GameControllerGetAxis(c, a) (0)

SDL_Window* g_window = nullptr;
SDL_Renderer* g_renderer = nullptr;
void ags_set_backgrounded(bool) {}
void ags_request_present() {}
void ags_mark_textures_lost() {}
void system3_set_audio_paused(bool) {}
void system3_handle_audio_device_removed(uint32_t) {}
void system3_retry_audio_device() {}
static void texthook_keywait() {}
#define WARNING(...) ((void)0)

class AGS {
public:
    int screen_width = 640, screen_height = 400;
    int window_width = 640, window_height = 400;
    void translate_mouse_coords(int*, int*) {}
};

class NACT {
public:
    AGS* ags = nullptr;
    SDL_GameController* sdl_gamecontroller = nullptr;
    bool terminate = false;
    bool mouse_move_enabled = false;
    bool handle_platform_event(const SDL_Event&) { return false; }
    void sys_sleep(int ms) { g_ticks += ms; pump_events(); }
    void quit(int) { terminate = true; }
    void handle_event(SDL_Event e);
    void pump_events();
    void process_next_event();
    uint8 get_key(bool notify_texthook = true);
    void wait_key_release(uint8_t mask = 0xff);
    void get_cursor(int* x, int* y);
    void set_cursor(int x, int y);
    int get_wheel();
    void show_quit_dialog();
};

""" + nact_input_code + r"""

static SDL_Event make_finger(Uint32 type, float x, float y, SDL_FingerID id) {
    SDL_Event e = {};
    e.type = type;
    e.tfinger.touchId = 1;
    e.tfinger.fingerId = id;
    e.tfinger.x = x;
    e.tfinger.y = y;
    e.tfinger.timestamp = g_ticks;
    return e;
}

int main() {
    AGS ags;
    NACT nact;
    nact.ags = &ags;
    system3_reset_input_state();

    // 1. 3-finger gesture release MUST NOT fire phantom right-click or left-click!
    g_live_fingers = { {1, 0.3f, 0.5f, 1.0f}, {2, 0.5f, 0.5f, 1.0f}, {3, 0.7f, 0.5f, 1.0f} };
    g_events.push_back(make_finger(SDL_FINGERDOWN, 0.3f, 0.5f, 1));
    g_events.push_back(make_finger(SDL_FINGERDOWN, 0.5f, 0.5f, 2));
    g_events.push_back(make_finger(SDL_FINGERDOWN, 0.7f, 0.5f, 3));
    assert(nact.get_key() == 0);

    // Lift finger 3 (2 left): must STILL be 0 (not 0x20!)
    g_live_fingers = { {1, 0.3f, 0.5f, 1.0f}, {2, 0.5f, 0.5f, 1.0f} };
    g_events.push_back(make_finger(SDL_FINGERUP, 0.7f, 0.5f, 3));
    assert(nact.get_key() == 0);
    // Motion on remaining fingers must also stay 0
    g_events.push_back(make_finger(SDL_FINGERMOTION, 0.52f, 0.5f, 2));
    assert(nact.get_key() == 0);

    // Lift finger 2 (1 left): must STILL be 0 (not 0x10!)
    g_live_fingers = { {1, 0.3f, 0.5f, 1.0f} };
    g_events.push_back(make_finger(SDL_FINGERUP, 0.5f, 0.5f, 2));
    assert(nact.get_key() == 0);
    g_events.push_back(make_finger(SDL_FINGERMOTION, 0.32f, 0.5f, 1));
    assert(nact.get_key() == 0);

    // Lift final finger 1 (0 left): stays 0 and resets gesture state
    g_live_fingers.clear();
    g_events.push_back(make_finger(SDL_FINGERUP, 0.3f, 0.5f, 1));
    assert(nact.get_key() == 0);

    // 2. 2-finger gesture release MUST NOT downgrade to left-click (0x10)!
    g_live_fingers = { {10, 0.4f, 0.5f, 1.0f}, {11, 0.6f, 0.5f, 1.0f} };
    g_events.push_back(make_finger(SDL_FINGERDOWN, 0.4f, 0.5f, 10));
    g_events.push_back(make_finger(SDL_FINGERDOWN, 0.6f, 0.5f, 11));
    assert(nact.get_key() == 0x20);
    assert(system3_last_key_from_pointer() == true);

    // Lift finger 11 (1 left): MUST be 0, NOT 0x10!
    g_live_fingers = { {10, 0.4f, 0.5f, 1.0f} };
    g_events.push_back(make_finger(SDL_FINGERUP, 0.6f, 0.5f, 11));
    assert(nact.get_key() == 0);
    // Motion on last finger of 2-finger gesture MUST NOT downgrade to 0x10!
    g_events.push_back(make_finger(SDL_FINGERMOTION, 0.41f, 0.5f, 10));
    assert(nact.get_key() == 0);

    // Lift finger 10 -> gesture ends
    g_live_fingers.clear();
    g_events.push_back(make_finger(SDL_FINGERUP, 0.4f, 0.5f, 10));
    assert(nact.get_key() == 0);

    // 3. Subsequent quick single-finger tap -> 0x10 AND system3_last_key_from_pointer() == true
    g_ticks += 10;
    g_events.push_back(make_finger(SDL_FINGERDOWN, 0.25f, 0.5f, 20));
    g_events.push_back(make_finger(SDL_FINGERUP, 0.25f, 0.5f, 20));
    assert(nact.get_key() == 0x10);
    assert(system3_last_key_from_pointer() == true);
    int cx = 0, cy = 0;
    nact.get_cursor(&cx, &cy);
    assert(cx == 160 && cy == 200);

    // 4. Keyboard Return -> 0x10 AND system3_last_key_from_pointer() == false
    g_keys[SDL_SCANCODE_RETURN] = 1;
    assert(nact.get_key() == 0x10);
    assert(system3_last_key_from_pointer() == false);
    g_keys[SDL_SCANCODE_RETURN] = 0;

    puts("OK");
    return 0;
}
"""
        out = _compile_and_run_cpp(
            harness,
            [],
            [sys3_build, sys3_up, sys3_up / "sys"],
            extra_cflags=["-fno-rtti", *_pkg_flags("sdl2", "--cflags")],
        )
        self.assertEqual(out, "OK")

    def test_05_vsp_vsp2l_gl3_gm3_pms_bounds_and_ags_pixel_box_asan(self):
        """P1: VSP/VSP2L/GL3/GM3/PMS malformed data never stack-overflows; AGS pixel/box bounds."""
        sys3_build, sys3_up = self._require_sys3_build()
        sdl2_ttf_src = sys3_build / "_deps" / "sdl2_ttf-src"
        harness = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <vector>
#include <SDL.h>

#define private public
#include "config.h"
#include "ags.h"
#undef private

// Minimal stubs for AGS methods referenced by ags_*.cpp
void AGS::invalidate_screen(int sx, int sy, int width, int height) {
    SDL_Rect r = {sx, sy, width, height};
    SDL_UnionRect(&dirty_rect, &r, &dirty_rect);
}
void AGS::box_fill(int, int, int, int, int, uint8) {}
void AGS::box_line(int, int, int, int, int, uint8) {}
void AGS::draw_window(int, int, int, int, bool, uint8, uint8) {}
void AGS::draw_gaiji(int, int, int, const uint8_t[32], int, uint8) {}

// Helper to construct a minimal AGS instance for CG decoder & pixel/box tests
struct DummyGameId { GameId gid; };

int main() {
    SDL_Init(0);
    // Construct a bare GameId via aligned storage (we only access sys_ver/game)
    alignas(GameId) uint8_t gid_buf[sizeof(GameId)] = {};
    GameId* gid = reinterpret_cast<GameId*>(gid_buf);
    gid->sys_ver = 3;
    gid->game = GameId::RANCE4;

    alignas(AGS) uint8_t ags_buf[sizeof(AGS)] = {};
    AGS* ags = reinterpret_cast<AGS*>(ags_buf);
    // Placement-init the reference & pointers needed by load_* and pixel/box helpers
    memcpy(&ags->game_id, &gid, sizeof(gid)); // not portable for ref; instead construct a helper subclass!
    SDL_Quit();
    return 0;
}
"""
        # Better: construct via a clean subclass helper with real GameId reference!
        harness = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <vector>
#include <SDL.h>

#define private public
#include "config.h"
#include "ags.h"
#undef private

SDL_Window* g_window = nullptr;
SDL_Renderer* g_renderer = nullptr;
void sys_error(const char*, ...) { abort(); }
void sys_warning(const char*, ...) {}
SDL_RWops* open_resource(const char*, const char*) { return nullptr; }
void AGS::draw_gaiji(int, int, int, const uint8_t*, int, uint8_t) {}

void AGS::invalidate_screen(int sx, int sy, int width, int height) {
    SDL_Rect r = {sx, sy, width, height};
    SDL_UnionRect(&dirty_rect, &r, &dirty_rect);
}

struct TestAGS : public AGS {
    TestAGS(const Config& cfg, const GameId& gid) : AGS(cfg, gid) {}
};

// Provide dummy AGS ctor/dtor so we don't need SDL window/TTF
AGS::AGS(const Config&, const GameId& gid) : game_id(gid) {
    sdlTexture = nullptr;
    scanline_texture = nullptr;
    screen_width = 640;
    screen_height = 400;
    window_width = 640;
    window_height = 400;
    for (int i = 0; i < 3; i++) {
        hBmpScreen[i] = SDL_CreateRGBSurfaceWithFormat(0, 640, 480, 8, SDL_PIXELFORMAT_INDEX8);
        vram[i] = reinterpret_cast<uint8_t(*)[640]>(hBmpScreen[i]->pixels);
    }
    screen_palette = hBmpScreen[0]->format->palette;
    program_palette = SDL_AllocPalette(256);
    get_palette = true;
    extract_palette = true;
    extract_cg = true;
    palette_bank = -1;
    menu_fix = false;
    dest_screen = 0;
    src_screen = 0;
    dirty_rect = {0, 0, 0, 0};
}

AGS::~AGS() {
    SDL_FreePalette(program_palette);
    for (int i = 0; i < 3; i++) SDL_FreeSurface(hBmpScreen[i]);
}

int main() {
    SDL_Init(0);
    alignas(GameId) uint8_t gid_raw[sizeof(GameId)] = {};
    GameId* gid = reinterpret_cast<GameId*>(gid_raw);
    gid->sys_ver = 3;
    gid->game = GameId::RANCE4;

    alignas(Config) uint8_t cfg_raw[sizeof(Config)] = {};
    const Config* dummy_cfg = reinterpret_cast<const Config*>(cfg_raw);
    TestAGS ags(*dummy_cfg, *gid);

    // 1. VSP: truncated header
    assert(!ags.load_vsp(std::vector<uint8_t>(10, 0), true, -1));
    // VSP: height > 480 (stack overflow in unpatched code!)
    {
        std::vector<uint8_t> d(0x40, 0);
        d[4] = 1; d[5] = 0;   // ex = 1 -> width = 1
        d[6] = 0x20; d[7] = 2; // ey = 544 -> height = 544 > 480
        assert(!ags.load_vsp(d, false, -1));
    }
    // VSP: runaway RLE (d1=1, length=255+1=256 on height=480 with 2 runs -> 512 > 480!)
    {
        std::vector<uint8_t> d(0x3a, 0);
        d[4] = 1; // width = 1
        d[6] = 0xe0; d[7] = 1; // height = 480
        // Plane 0: two runs of 256 (512 > 480) + truncated tail
        d.push_back(1); d.push_back(255); d.push_back(0xAA);
        d.push_back(1); d.push_back(255); d.push_back(0x55);
        d.push_back(2); d.push_back(255); d.push_back(0x11); d.push_back(0x22);
        CG cg = ags.load_vsp(d, false, -1);
        assert(cg.surface() != nullptr);
    }

    // 2. VSP2L: truncated header & height > 200 & runaway RLE
    assert(!ags.load_vsp2l(std::vector<uint8_t>(10, 0), -1));
    {
        std::vector<uint8_t> d(0x20, 0);
        d[4] = 1;
        d[6] = 250; // height = 250 > 200
        assert(!ags.load_vsp2l(d, -1));
    }
    {
        std::vector<uint8_t> d(0x1a, 0);
        d[4] = 1;
        d[6] = 200;
        d.push_back(1); d.push_back(255); d.push_back(0xFF);
        CG cg = ags.load_vsp2l(d, -1);
        assert(cg.surface() != nullptr);
    }

    // 3. GL3 & GM3: width > 80 (transfer loop stack OOB before max_w clamp!)
    assert(!ags.load_gl3(std::vector<uint8_t>(16, 0), false, -1));
    assert(!ags.load_gm3(std::vector<uint8_t>(16, 0), -1));
    {
        std::vector<uint8_t> d(0x40, 0);
        d[0x30] = 0x00; d[0x31] = 0x80; // sx=0, sy=0
        d[0x32] = 100; d[0x33] = 0;     // width = 100 > 80!
        d[0x34] = 2; d[0x35] = 0;       // height = 2
        CG cg1 = ags.load_gl3(d, false, -1);
        assert(cg1.surface() != nullptr);
        CG cg2 = ags.load_gm3(d, -1);
        assert(cg2.surface() != nullptr);
    }

    // 4. PMS: truncated header (< 0x320) and negative width (ex < sx)
    assert(!ags.load_pms(1, std::vector<uint8_t>(100, 0), false, -1));
    {
        std::vector<uint8_t> d(0x320, 0);
        d[0] = 20; d[4] = 10; // sx=20, ex=10 -> width = -9 <= 0
        assert(!ags.load_pms(1, d, false, -1));
    }

    // 5. AGS::open_menu_window with 0 height (menu_fix=false, menu.pos.y=2, w.save=true, w.frame=false)
    //    MUST NOT crash on w.screen.palette()!
    ags.menu_w[0].reset(10, 10, 100, 100, false, true);
    ags.menu.pos = {2, 2}; // ey = 10 + 2 - 3 = 9 -> height = 0!
    ags.menu.font_size = 16;
    ags.open_menu_window(1);
    assert(!ags.menu_w[0].screen);

    // 6. AGS::get_pixel / set_pixel bounds & invalidate_screen
    ags.dirty_rect = {0, 0, 0, 0};
    ags.set_pixel(-1, 0, 0, 5);
    ags.set_pixel(3, 0, 0, 5);
    ags.set_pixel(0, -1, 0, 5);
    ags.set_pixel(0, 640, 0, 5);
    ags.set_pixel(0, 0, 480, 5);
    assert(ags.get_pixel(0, 640, 480) == 0);
    assert(ags.dirty_rect.w == 0 && ags.dirty_rect.h == 0);
    ags.set_pixel(0, 12, 34, 77);
    assert(ags.get_pixel(0, 12, 34) == 77);
    assert(ags.dirty_rect.x == 12 && ags.dirty_rect.y == 34 && ags.dirty_rect.w == 1 && ags.dirty_rect.h == 1);

    // 7. AGS::set_box & draw_box bounds (index 0 / 21 must not OOB)
    ags.set_box(0, 1, 0, 0, 10, 10);
    ags.set_box(21, 1, 0, 0, 10, 10);
    ags.draw_box(-1);
    ags.draw_box(21);

    SDL_Quit();
    puts("OK");
    return 0;
}
"""
        out = _compile_and_run_cpp(
            harness,
            [
                sys3_build / "ags_vsp.cpp",
                sys3_build / "ags_vsp2l.cpp",
                sys3_build / "ags_gl3.cpp",
                sys3_build / "ags_gm3.cpp",
                sys3_build / "ags_pms.cpp",
                sys3_build / "ags_window.cpp",
                sys3_build / "ags_draw.cpp",
                sys3_build / "dri.cpp",
                sys3_build / "fileio.cpp",
            ],
            [sys3_build, sys3_up, sys3_up / "sys", sdl2_ttf_src],
            extra_cflags=["-fno-rtti", *_pkg_flags("sdl2", "--cflags")],
            extra_ldflags=_pkg_flags("sdl2", "--libs"),
        )
        self.assertEqual(out, "OK")

    def test_06_system3_remaining_patches_verified(self):
        """Verify all remaining Legacy system3 patches in generated sources."""
        sys3_build, _ = self._require_sys3_build()
        gk = (sys3_build / "nact_gakuenking.cpp").read_text(encoding="utf-8")
        self.assertIn("system3_last_key_from_pointer()", gk)
        self.assertIn("map_out_of_bounds_tile = data[SAVE_OFF_OOB_TILE];", gk)
        self.assertIn("path.clear();", gk)
        self.assertIn("key_last_mode = -1;", gk)
        self.assertIn("map_view_drawn = false;", gk)
        self.assertIn("map_sprite_drawn = false;", gk)
        self.assertIn("if (VAR_TROOP_COUNT_FULL == 0 && VAR_UNASSIGNED_TROOPS > 0)", gk)

        nact_cpp = (sys3_build / "nact.cpp").read_text(encoding="utf-8")
        self.assertIn("std::vector<uint8_t> buf(9510);", nact_cpp)
        self.assertIn("sco.set_call_stack({});", nact_cpp)
        self.assertIn("return fio->tell() == 9510;", nact_cpp)
        self.assertNotIn("assert(fio->tell() == 9510);", nact_cpp)

        nact_sys3 = (sys3_build / "nact_sys3.cpp").read_text(encoding="utf-8")
        self.assertIn("mako->stop_music();", nact_sys3)
        self.assertIn("mako->amse.open(", nact_sys3)
        self.assertIn("if (menu_items.empty())", nact_sys3)

        cursor_cpp = (sys3_build / "ags_cursor.cpp").read_text(encoding="utf-8")
        self.assertIn("SDL_CreateCursor(data, mask, 32, 32, 2, 2);", cursor_cpp)

        mako_cpp = (sys3_build / "mako.cpp").read_text(encoding="utf-8")
        self.assertIn("free(const_cast<char*>(p));", mako_cpp)

        ags_cpp = (sys3_build / "ags.cpp").read_text(encoding="utf-8")
        self.assertIn("g_ags_tex_w = sdlTexture ? screen_width : 0;", ags_cpp)
        self.assertIn("g_ags_tex_h = sdlTexture ? screen_height : 0;", ags_cpp)

        ags_text = (sys3_build / "ags_text.cpp").read_text(encoding="utf-8")
        self.assertIn("if (size <= 0 || dest < 0 || dest >= 3)", ags_text)


class DeepAuditXSystem35Regressions(unittest.TestCase):
    """xsystem35 P0/P1 deep-audit regressions."""

    def test_10_event_inject_mouse_button_left_click_for_sact(self):
        """P0: event_inject_mouse_button(SDL_BUTTON_LEFT) MUST send AGSEVENT_BUTTON_LEFT and set coords."""
        harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "portab.h"
#include "system.h"
#include "nact.h"
#include "ags.h"
#include "input.h"
#include "event.h"
#include "alicehub_bridge.h"
#include "scheduler.h"
#include "hacks.h"

NACTINFO nact_storage;
NACTINFO *nact = &nact_storage;
SDL_Renderer *gfx_renderer = NULL;
SDL_Window *gfx_window = NULL;
SDL_Surface *main_surface = NULL;
enum gameId game_id = GAME_UNKNOWN;
bool scheduler_yield_requested = false;
extern bool event_rawkey_down(unsigned code);

// Minimal stubs required by event.c
void sys_message(int lv, char *fmt, ...) { (void)lv; (void)fmt; }
bool msgskip_isSkipping(void) { return false; }
bool msgskip_isActivated(void) { return false; }
void msgskip_activate(bool s) { (void)s; }
void msgskip_on_input(void) {}
void gfx_getViewSize(int *w, int *h) { *w = 640; *h = 480; }
void gfx_updateScreen(void) {}
void gfx_setFullscreen(bool on) { (void)on; }
bool gfx_isFullscreen(void) { return false; }
void gfx_setWindowSize(int w, int h) { (void)w; (void)h; }
void gfx_toggle_fullscreen(void) {}
void gfx_convertEventCoordinates(SDL_Event *e) { (void)e; }
void gfx_handleRenderReset(void) {}
void gfx_requestRedraw(void) {}
void menu_open(void) {}
void menu_quitmenu_open(void) {}
void menu_gtk_do_event(void) {}
bool modal_handle_event(SDL_Event *e) { (void)e; return false; }
void mixer_pause_all(bool paused) { (void)paused; }
void mixer_handle_device_removed(void) {}
void mixer_retry_audio_device(void) {}
void volume_on_window_focus(bool focused) { (void)focused; }
bool sys_is_quit_requested(void) { return false; }
void scheduler_on_event(enum scheduler_event e) { (void)e; }
void cursor_set_pos(int x, int y) { (void)x; (void)y; }
void nact_quit(bool force) { (void)force; }
void mus_suspend(void) {}
void mus_resume(void) {}
void ags_updateFull(void) {}
bool sdl_GetRenderViewport(SDL_Renderer *r, SDL_Rect *rect) { (void)r; rect->x=0; rect->y=0; rect->w=640; rect->h=480; return true; }
void texthook_keywait(void) {}
void gfx_notify_screen_dirty(void) {}
void sys_show_message_box(enum messagebox_type type, const char *title, const char *msg) { (void)type; (void)title; (void)msg; }

static int cb_count = 0;
static agsevent_t cb_events[16];
static void test_eventcb(agsevent_t *e) {
    assert(cb_count < 16);
    cb_events[cb_count++] = *e;
}

int main(void) {
    memset(nact, 0, sizeof(*nact));
    nact->ags.eventcb = test_eventcb;

    // Inject LEFT press & release at (123, 234)
    event_inject_mouse_button(SDL_BUTTON_LEFT, true, 123, 234);
    assert(event_rawkey_down(KEY_MOUSE_LEFT) == true);
    event_inject_mouse_button(SDL_BUTTON_LEFT, false, 123, 234);
    assert(event_rawkey_down(KEY_MOUSE_LEFT) == false);

    assert(cb_count == 2);
    assert(cb_events[0].type == AGSEVENT_BUTTON_PRESS);
    assert(cb_events[0].code == AGSEVENT_BUTTON_LEFT);
    assert(cb_events[0].mousex == 123 && cb_events[0].mousey == 234);
    assert(cb_events[1].type == AGSEVENT_BUTTON_RELEASE);
    assert(cb_events[1].code == AGSEVENT_BUTTON_LEFT);
    assert(cb_events[1].mousex == 123 && cb_events[1].mousey == 234);

    // Inject RIGHT click with (-1, -1) keeps previous mouse_pos (123, 234)
    event_inject_mouse_button(SDL_BUTTON_RIGHT, true, -1, -1);
    assert(cb_count == 3);
    assert(cb_events[2].code == AGSEVENT_BUTTON_RIGHT);
    assert(cb_events[2].mousex == 123 && cb_events[2].mousey == 234);
    event_inject_mouse_button(SDL_BUTTON_RIGHT, false, -1, -1);

    // Unknown button must NOT dispatch bogus AGSEVENT_BUTTON_LEFT
    int before = cb_count;
    event_inject_mouse_button(99, true, 10, 10);
    assert(cb_count == before);

    puts("OK");
    return 0;
}
"""
        out = _compile_and_run_c(
            harness,
            [XSYS35_SRC / "event.c"],
            extra_cflags=_pkg_flags("sdl2", "--cflags"),
            extra_ldflags=_pkg_flags("sdl2", "--libs"),
        )
        self.assertEqual(out, "OK")

    def test_11_core_vm_tpp_top_op_mul_svar_cmdd_savedata_hankaku_filecheck(self):
        """P1: TPP/TOP order, OP_MUL uint32, svar_append self-alias, DF bounds, QE/QP/LP, hankaku, mkdir_p."""
        harness = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "portab.h"
#include "system.h"
#include "nact.h"
#include "variable.h"
#include "scenario.h"
#include "cali.h"
#include "savedata.h"
#include "hankaku.h"
#include "filecheck.h"

NACTINFO nact_storage;
NACTINFO *nact = &nact_storage;

// Stubs for scenario.c / savedata.c / cmdd.c
static int last_msg_x = -1, last_msg_y = -1;
void msg_setMessageLocation(int x, int y) { last_msg_x = x; last_msg_y = y; }
void msg_setFontSize(int s) { (void)s; }
void sel_setFontSize(int s) { (void)s; }
void ags_setAntialiasedStringMode(bool on) { (void)on; }
void sys_reset(void) {}
void mus_reset(void) {}
void ags_reset(void) {}
void msg_reset(void) {}
void sel_reset(void) {}
void msgskip_on_jump(void) {}
void dbg_onsleep(void) {}
bool dbg_trapped(void) { return false; }
static uint8_t test_sco[256];
static dridata fake_dri = { .data = test_sco, .size = sizeof(test_sco) };
dridata *ald_getdata(DRIFILETYPE type, int no) { (void)type; (void)no; return &fake_dri; }
void ald_freedata(dridata *d) { (void)d; }
void nact_reset(void) {}
void sys_exit(int code) { (void)code; abort(); }
void sys_error(char *fmt, ...) { (void)fmt; abort(); }
void sys_message(int lv, char *fmt, ...) { (void)lv; (void)fmt; }
void sl_restoreTextColor(uint8_t type, uint8_t color) { (void)type; (void)color; }
void sl_restoreTextSize(uint8_t type, int size) { (void)type; (void)size; }

int main(void) {
    v_init();
    svar_init(64);
    assert(sl_init());

    // 1. TPP/TOP (STACK_TEXTLOC) pops y then x!
    sl_pushTextLoc(123, 456);
    sl_popState(STACK_TEXTLOC);
    assert(last_msg_x == 123 && last_msg_y == 456);

    // 2. svar_set and svar_append self-aliasing (zero UAF / heap overrun!)
    svar_set(1, "hello");
    svar_set(1, svar_get(1));
    assert(strcmp(svar_get(1), "hello") == 0);
    svar_set(1, svar_get(1) + 2);
    assert(strcmp(svar_get(1), "llo") == 0);
    svar_append(1, svar_get(1));
    assert(strcmp(svar_get(1), "llollo") == 0);
    svar_append(1, svar_get(1) + 3);
    assert(strcmp(svar_get(1), "llollollo") == 0);

    // 3. format_number / format_number_zenkaku width > 255 clamp (no stack overflow!)
    {
        char buf256[256];
        char buf512[512];
        char *r1 = format_number(42, 600, buf256);
        assert(strlen(r1) == 255);
        assert(strcmp(r1 + 253, "42") == 0);
        char *r2 = format_number_zenkaku(42, 600, buf512);
        assert(strlen(r2) == 510);
    }

    // 4. mkdir_p("") returns -1 with EINVAL (no stack OOB read!)
    errno = 0;
    assert(mkdir_p("") == -1);
    assert(errno == EINVAL);

    // 5. QE (save_vars_to_file) rejects cnt <= 0 and v_sliceSize <= 0
    char tmpdir[] = "/tmp/xsys35_save_XXXXXX";
    assert(mkdtemp(tmpdir) != NULL);
    fc_init(tmpdir);
    assert(v_allocatePage(1, 10, true));
    struct VarRef ref_bad_cnt = { .var = 1, .page = 1, .index = 0 };
    assert(save_vars_to_file("qe_bad.dat", &ref_bad_cnt, 0) == SAVE_SAVEERR);
    assert(save_vars_to_file("qe_bad.dat", &ref_bad_cnt, -5) == SAVE_SAVEERR);
    struct VarRef ref_bad_idx = { .var = 1, .page = 1, .index = 15 };
    assert(save_vars_to_file("qe_bad.dat", &ref_bad_idx, 5) == SAVE_SAVEERR);

    // 6. QP / LP (save_savePartial / save_loadPartial) validates vref->index + cnt <= page_hdr.size / 2!
    char savepath[256];
    snprintf(savepath, sizeof(savepath), "%s/save0.asd", tmpdir);
    nact->files.save_fname[0] = savepath;
    assert(v_allocatePage(2, 10, true));
    for (int i = 0; i < 10; i++) {
        varPage[1].value[i] = 100 + i;
        varPage[2].value[i] = 200 + i;
    }
    assert(save_saveAll(0) == SAVE_SAVEOK1);
    // Now resize page 1 in memory to 20 elements (larger than saved page 1's 10 elements!)
    // Trying to LP/QP 15 elements from page 1 MUST fail instead of reading/overwriting page 2!
    assert(v_allocatePage(1, 20, true));
    struct VarRef ref_over = { .var = 1, .page = 1, .index = 0 };
    assert(save_loadPartial(0, &ref_over, 15) == SAVE_LOADERR);
    assert(save_savePartial(0, &ref_over, 15) == SAVE_SAVEERR);
    // Reading 10 elements (within saved page_hdr.size) MUST succeed!
    assert(save_loadPartial(0, &ref_over, 10) == SAVE_LOADOK);
    assert(varPage[1].value[9] == 109);

    unlink(savepath);
    rmdir(tmpdir);
    fc_fini();
    puts("OK");
    return 0;
}
"""
        out = _compile_and_run_c(
            harness,
            [
                XSYS35_SRC / "scenario.c",
                XSYS35_SRC / "variable.c",
                XSYS35_SRC / "cali.c",
                XSYS35_SRC / "cmdd.c",
                XSYS35_SRC / "savedata.c",
                XSYS35_SRC / "hankaku.c",
                XSYS35_SRC / "filecheck.c",
                XSYS35_SRC / "utfsjis.c",
            ],
            extra_cflags=_pkg_flags("sdl2", "--cflags"),
            extra_ldflags=["-lz"],
        )
        self.assertEqual(out, "OK")

    def test_12_op_mul_cali_and_cmdd_df_sysvar_index(self):
        """P1: cali.c OP_MUL uint32 saturation (50000*50000==65535) and cmdd.c DF page==0 index bounds."""
        harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "portab.h"
#include "system.h"
#include "nact.h"
#include "variable.h"
#include "scenario.h"
#include "cali.h"

NACTINFO nact_storage;
NACTINFO *nact = &nact_storage;

void commandDF(void);

// Mock scenario stream globals used by inline sl_getc/sl_getPage/sl_getIndex
const uint8_t *sl_sco = NULL;
int sl_page = 0;
int sl_index = 0;
int sl_getcAt(int addr) { return sl_sco[addr]; }
void sys_exit(int code) { (void)code; abort(); }
void sys_error(char *fmt, ...) { (void)fmt; abort(); }
void sys_message(int lv, char *fmt, ...) { (void)lv; (void)fmt; }

int main(void) {
    v_init();

    // 1. OP_MUL: sysVar[1] = 50000, sysVar[2] = 50000 -> var1 * var2 MUST saturate to 65535 (no int32 UB!)
    sysVar[1] = 50000;
    sysVar[2] = 50000;
    // Bytecode: VAR1 (0x81), VAR2 (0x82), OP_MUL (0x77), OP_END (0x7f)
    static const uint8_t mul_bc[] = { 0x81, 0x82, 0x77, 0x7f };
    sl_sco = mul_bc; sl_index = 0;
    int res = getCaliValue();
    assert(res == 65535);

    // 2. commandDF with page == 0 indexed near end of sysVar (VAR10[SYSVAR_MAX - 15], cnt=100, val=777)
    //    SYSVAR_MAX is 65537; var=10, idx=65522 -> ref.index = 65532 -> only 5 slots left (65532..65536)!
    //    Before fix: maxlen = SYSVAR_MAX - 10 = 65527 -> wrote 95 elements PAST sysVar[]!
    //    Bytecode for getCaliArray: 0xc0, 0x01, var_hi=0, var_lo=10,
    //      index expression: sysVar[3] (0x83), OP_END (0x7f), OP_END (0x7f)
    //    followed by cnt: sysVar[4] (0x84), OP_END (0x7f)
    //    followed by val: sysVar[5] (0x85), OP_END (0x7f)
    sysVar[3] = 65522;
    sysVar[4] = 100;
    sysVar[5] = 777;
    static const uint8_t df_bc[] = {
        0xc0, 0x01, 0x00, 10, 0x83, 0x7f, 0x7f,
        0x84, 0x7f,
        0x85, 0x7f,
    };
    sl_sco = df_bc; sl_index = 0;
    commandDF();
    assert(sysVar[65531] == 0);
    for (int i = 65532; i < SYSVAR_MAX; i++) {
        assert(sysVar[i] == 777);
    }

    // 3. commandDF with OOB index (var=10, idx=65535 -> index=65545 >= SYSVAR_MAX): getCaliArray returns false!
    sysVar[3] = 65535;
    sysVar[4] = 5;
    sysVar[5] = 999;
    sl_sco = df_bc; sl_index = 0;
    commandDF();
    assert(sl_index == (int)sizeof(df_bc)); // all args consumed cleanly!

    puts("OK");
    return 0;
}
"""
        out = _compile_and_run_c(
            harness,
            [
                XSYS35_SRC / "cali.c",
                XSYS35_SRC / "cmdd.c",
                XSYS35_SRC / "variable.c",
                XSYS35_SRC / "utfsjis.c",
            ],
            extra_cflags=_pkg_flags("sdl2", "--cflags"),
        )
        self.assertEqual(out, "OK")

    def test_13_shcalc_sharray_s3xmusic_gpx_ags_alpha_and_sact(self):
        """P1: ShCalc Mul/Div/reset, ShArray MulAtArray, S3xMusic FadePlay, Gpx NULL alpha, AGS alpha/clip, SACT."""
        harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <SDL.h>
#include "portab.h"
#include "system.h"
#include "nact.h"
#include "ags.h"
#include "modules.h"
#include "Gpx/surface.h"
#include "Gpx/ngraph.h"
#include "SACT/sact.h"
#include "SACT/sprite.h"
#include "SACT/sactcg.h"
#include "SACT/sactstring.h"

NACTINFO nact_storage;
NACTINFO *nact = &nact_storage;
sact_t sact;
SDL_Surface *main_surface = NULL;
const uint8_t *sl_sco = NULL;
int sl_page = 0;
int sl_index = 0;

// --- Bytecode feed for module calls ---
static vmvar_t mock_vars[64];
static int val_queue[32];
static int val_q_pos = 0, val_q_len = 0;
static vmvar_t *var_queue[32];
static int var_q_pos = 0, var_q_len = 0;

static void reset_q(void) { val_q_pos = val_q_len = var_q_pos = var_q_len = 0; }
static void push_val(int v) { val_queue[val_q_len++] = v; }
static void push_var(vmvar_t *p) { var_queue[var_q_len++] = p; }

int getCaliValue(void) { assert(val_q_pos < val_q_len); return val_queue[val_q_pos++]; }
vmvar_t *getCaliVariable(void) { assert(var_q_pos < var_q_len); return var_queue[var_q_pos++]; }

// --- S3xMusic mock captures ---
static int pcm_vol_slot = -1, pcm_vol_lv = -1;
static int pcm_start_slot = -1, pcm_start_loop = -999;
bool musbgm_play(int no, int time, int vol, int loop) { (void)no; (void)time; (void)vol; (void)loop; return true; }
void musbgm_stop(int no, int time) { (void)no; (void)time; }
void musbgm_fade(int no, int time, int vol) { (void)no; (void)time; (void)vol; }
int musbgm_getpos(int no) { (void)no; return 0; }
bool musbgm_isplaying(int no) { (void)no; return false; }
bool muspcm_load_bgm(int slot, int no) { (void)slot; (void)no; return true; }
void muspcm_unload(int slot) { (void)slot; }
bool muspcm_start(int slot, int loop) { pcm_start_slot = slot; pcm_start_loop = loop; return true; }
void muspcm_stop(int slot) { (void)slot; }
void muspcm_fadeout(int slot, int msec) { (void)slot; (void)msec; }
void muspcm_setvol(int slot, int lv) { pcm_vol_slot = slot; pcm_vol_lv = lv; }
bool muspcm_isplaying(int slot) { (void)slot; return false; }

// --- Stubs for SACT / Gpx ---
void sys_exit(int c) { (void)c; abort(); }
void sys_error(char *fmt, ...) { (void)fmt; abort(); }
void sys_message(int lv, char *fmt, ...) { (void)lv; (void)fmt; }
uint32_t sys_get_ticks(void) { return 0; }
void sp_update_clipped(void) {}
void sp_updateme(sprite_t *sp) { (void)sp; }
void sp_draw(sprite_t *sp) { (void)sp; }
void sp_draw_dmap(void *d, void *u) { (void)d; (void)u; }
void sp_sw_setup(sprite_t *sp) { (void)sp; }
void sp_get_setup(sprite_t *sp) { (void)sp; }
void sp_put_setup(sprite_t *sp) { (void)sp; }
void sp_anime_setup(sprite_t *sp) { (void)sp; }
void smsg_add(const char *s) { (void)s; }
void smsg_update(sprite_t *sp) { (void)sp; }
void spev_callback(agsevent_t *e) { (void)e; }
SDL_Surface *cg_load_as_sdlsurface(int no) { (void)no; return NULL; }
bool ald_is_linked(DRIFILETYPE type, int no) { (void)type; (void)no; return false; }
SDL_Surface *gfx_createSurfaceView(SDL_Surface *sf, int x, int y, int w, int h) { (void)sf;(void)x;(void)y;(void)w;(void)h; return NULL; }
void gfx_FlipSurfaceHorizontal(SDL_Surface *s) { (void)s; }
void gfx_FlipSurfaceVertical(SDL_Surface *s) { (void)s; }
SDL_Surface *ags_drawStringToSurface(const char *s, int r, int g, int b, FontSpec font) { (void)s;(void)r;(void)g;(void)b;(void)font; return NULL; }
surface_t *sf_create_surface(int w, int h) { (void)w;(void)h; return NULL; }
void sf_free(surface_t *s) { (void)s; }
void gr_expand_color_blend(surface_t *d, int dx, int dy, surface_t *s, int sx, int sy, int sw, int sh, int r, int g, int b) { (void)d;(void)dx;(void)dy;(void)s;(void)sx;(void)sy;(void)sw;(void)sh;(void)r;(void)g;(void)b; }
void sgenrand(unsigned long s) { (void)s; }
double genrand(void) { return 0.5; }

bool ags_clipCopyRect(const SDL_Rect *sw, const SDL_Rect *dw, int *sx, int *sy, int *dx, int *dy, int *w, int *h) {
    SDL_Rect sr = { *sx, *sy, *w, *h };
    if (!SDL_IntersectRect(&sr, sw, &sr)) return false;
    *dx += sr.x - *sx; *dy += sr.y - *sy;
    *sx = sr.x; *sy = sr.y; *w = sr.w; *h = sr.h;
    SDL_Rect dr = { *dx, *dy, *w, *h };
    if (!SDL_IntersectRect(&dr, dw, &dr)) return false;
    *sx += dr.x - *dx; *sy += dr.y - *dy;
    *dx = dr.x; *dy = dr.y; *w = dr.w; *h = dr.h;
    return *w > 0 && *h > 0;
}

static void call_mod(const Module *m, const char *name) {
    for (int i = 0; i < m->nfunc; i++) {
        if (strcmp(m->funcs[i].name, name) == 0) {
            m->funcs[i].entrypoint();
            return;
        }
    }
    assert(!"function not found");
}

static int prev_cb_hits = 0;
static void dummy_prev_callback(void) { prev_cb_hits++; }

int main(void) {
    SDL_Init(0);

    // 1. ShCalc: MulIntNum16 / DivIntNum16 numbase scaling + NumToRate overflow + reset
    reset_q(); push_val(100); call_mod(&module_ShCalc, "SetIntNumBase");
    mock_vars[0] = 30;
    reset_q(); push_var(&mock_vars[0]); call_mod(&module_ShCalc, "SetIntNum16");
    mock_vars[1] = 4;
    reset_q(); push_var(&mock_vars[1]); call_mod(&module_ShCalc, "MulIntNum16");
    mock_vars[2] = 0;
    reset_q(); push_var(&mock_vars[2]); call_mod(&module_ShCalc, "GetIntNum16");
    assert(mock_vars[2] == 120);

    mock_vars[1] = 3;
    reset_q(); push_var(&mock_vars[1]); call_mod(&module_ShCalc, "DivIntNum16");
    mock_vars[2] = 0;
    reset_q(); push_var(&mock_vars[2]); call_mod(&module_ShCalc, "GetIntNum16");
    assert(mock_vars[2] == 40);

    // NumToRate: 50000 * 50000 / 50000 == 50000 (no signed int32 overflow!)
    mock_vars[3] = 0;
    reset_q(); push_val(50000); push_val(50000); push_val(50000); push_val(0); push_var(&mock_vars[3]);
    call_mod(&module_ShCalc, "NumToRate");
    assert(mock_vars[3] == 50000);

    // ShCalc reset callback exists and clears state
    assert(module_ShCalc.reset != NULL);
    module_ShCalc.reset();
    mock_vars[2] = 999;
    reset_q(); push_var(&mock_vars[2]); call_mod(&module_ShCalc, "GetIntNum16");
    assert(mock_vars[2] == 0);

    // 2. ShArray: MulAtArray & GetAtArray uint32 saturation
    mock_vars[10] = 50000; mock_vars[11] = 50000;
    reset_q(); push_var(&mock_vars[10]); push_var(&mock_vars[11]); push_val(1);
    call_mod(&module_ShArray, "MulAtArray");
    assert(mock_vars[10] == 65535);

    mock_vars[12] = 50000; mock_vars[13] = 50000; mock_vars[14] = 0;
    reset_q(); push_var(&mock_vars[12]); push_val(2); push_val(2); push_var(&mock_vars[14]);
    call_mod(&module_ShArray, "GetAtArray");
    assert(mock_vars[14] == 65535);

    // 3. S3xMusic FadePlay ch=1 passes loop_count=0 directly AND calls muspcm_setvol(128, 75)
    reset_q(); push_val(1); push_val(500); push_val(75); push_val(0);
    call_mod(&module_S3xMusic, "FadePlay");
    assert(pcm_vol_slot == 128 && pcm_vol_lv == 75);
    assert(pcm_start_slot == 128 && pcm_start_loop == 0);

    // 4. Gpx & GETOFFSET_ALPHA with NULL alpha and non-zero (x, y) coordinates!
    surface_t no_alpha_src = { .width = 32, .height = 32, .sdl_surface = NULL, .alpha = NULL };
    assert(GETOFFSET_ALPHA(&no_alpha_src, 5, 7) == NULL);
    assert(GETOFFSET_ALPHA((surface_t *)NULL, 5, 7) == NULL);
    uint8_t dst_alpha[32 * 32];
    memset(dst_alpha, 0xAA, sizeof(dst_alpha));
    surface_t alpha_dst = { .width = 32, .height = 32, .sdl_surface = NULL, .alpha = dst_alpha };
    gr_copy_alpha_map(&alpha_dst, 4, 4, &no_alpha_src, 3, 5, 8, 8);
    // Destination rect must be zero-filled; outside stays 0xAA!
    assert(dst_alpha[4 * 32 + 4] == 0);
    assert(dst_alpha[0] == 0xAA);
    // NULL dst alpha must safely return without crashing
    gr_copy_alpha_map(&no_alpha_src, 4, 4, &alpha_dst, 3, 5, 8, 8);
    gr_fill_alpha_map(&no_alpha_src, 4, 4, 8, 8, 128);
    gr_fill_alpha_overborder(&no_alpha_src, 4, 4, 8, 8, 10, 20);
    gr_fill_alpha_underborder(&no_alpha_src, 4, 4, 8, 8, 10, 20);
    gr_copy_alpha_map_sprite(&no_alpha_src, 4, 4, &alpha_dst, 3, 5, 8, 8, 0);
    gr_copy_alpha_map_sprite(&alpha_dst, 4, 4, &no_alpha_src, 3, 5, 8, 8, 0);

    // 5. SACT callback chaining: sp_init preserves previous nact->callback and spev_main invokes it
    main_surface = sdl_CreateSurface(64, 64, SDL_PIXELFORMAT_XRGB8888);
    nact->callback = dummy_prev_callback;
    sp_init();
    assert(nact->callback == spev_main);
    prev_cb_hits = 0;
    nact->callback();
    assert(prev_cb_hits == 1);
    sp_reset();
    assert(nact->callback == dummy_prev_callback);

    // 6. SACT scg_partcopy: ARGB8888 transparent (0,0,0,0) outside + preserves src blendMode & alphaMod
    scg_create(1, 16, 16, 200, 100, 50, 128);
    cginfo_t *c1 = scg_addref(1);
    assert(c1 != NULL);
    SDL_SetSurfaceBlendMode(c1->sf, SDL_BLENDMODE_BLEND);
    SDL_SetSurfaceAlphaMod(c1->sf, 64);
    scg_partcopy(2, 1, 4, 4, 8, 8);
    SDL_BlendMode bm = SDL_BLENDMODE_NONE;
    Uint8 am = 0;
    SDL_GetSurfaceBlendMode(c1->sf, &bm);
    SDL_GetSurfaceAlphaMod(c1->sf, &am);
    assert(bm == SDL_BLENDMODE_BLEND && am == 64);
    cginfo_t *c2 = scg_addref(2);
    assert(c2 != NULL);
    assert(sdl_SurfaceFormat(c2->sf) == SDL_PIXELFORMAT_ARGB8888);
    // Pixel (0, 0) outside copied rect MUST be transparent (0, 0, 0, 0)
    uint32_t p_out = *(uint32_t *)PIXEL_AT(c2->sf, 0, 0);
    assert(p_out == 0x00000000u);
    // Pixel (5, 5) inside copied rect MUST have alpha == 128 (NOT blended with 64!)
    uint8_t a_in = *(uint8_t *)ALPHA_AT(c2->sf, 5, 5);
    assert(a_in == 128);
    scg_deref(c1);
    scg_deref(c2);
    scg_freeall();

    // 7. SACT sstr_reset sets idxmax = 0 so pushing after reset reallocates instead of NULL deref!
    sstr_init();
    sstr_reset();
    // Ensure sstr_push after reset doesn't crash (uses svar_get stub via variable.c)
    sstr_push(0);
    sstr_reset();

    SDL_DestroySurface(main_surface);
    SDL_Quit();
    puts("OK");
    return 0;
}
"""
        out = _compile_and_run_c(
            harness,
            [
                XSYS35_MOD / "ShCalc" / "ShCalc.c",
                XSYS35_MOD / "ShArray" / "ShArray.c",
                XSYS35_MOD / "S3xMusic" / "S3xMusic.c",
                XSYS35_MOD / "Gpx" / "graph_copy_amap.c",
                XSYS35_MOD / "Gpx" / "graph_fillrect_amap.c",
                XSYS35_MOD / "Gpx" / "graph.c",
                XSYS35_MOD / "SACT" / "sprite.c",
                XSYS35_MOD / "SACT" / "sprite_tevent.c",
                XSYS35_MOD / "SACT" / "sactcg.c",
                XSYS35_MOD / "SACT" / "sactstring.c",
                XSYS35_MOD / "SACT" / "list.c",
                XSYS35_SRC / "variable.c",
                XSYS35_SRC / "utfsjis.c",
            ],
            extra_includes=[XSYS35_MOD / "Gpx", XSYS35_MOD / "SACT"],
            extra_cflags=_pkg_flags("sdl2", "--cflags"),
            extra_ldflags=_pkg_flags("sdl2", "--libs"),
        )
        self.assertEqual(out, "OK")

    def test_14_ags_alpha_setpixel_and_negative_copy_origin_shift(self):
        """P1: ags_alpha_setPixel 8-bit NULL guard & ags_copyArea negative-coord origin shift."""
        harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <SDL.h>
#include "portab.h"
#include "system.h"
#include "nact.h"
#include "ags.h"
#include "gfx.h"
#include "effect.h"

NACTINFO nact_storage;
NACTINFO *nact = &nact_storage;
SDL_Surface *main_surface = NULL;

// Capture gfx_copyArea args to verify ags_clipCopyRect shifts origin properly!
static int cap_sx, cap_sy, cap_w, cap_h, cap_dx, cap_dy, cap_calls = 0;
void gfx_copyArea(int sx, int sy, int w, int h, int dx, int dy) {
    cap_sx = sx; cap_sy = sy; cap_w = w; cap_h = h; cap_dx = dx; cap_dy = dy;
    cap_calls++;
}

// Stubs for unused gfx/font/event/cursor/cg symbols referenced by ags.c
int gfx_Initialize(const char *d) { (void)d; return 0; }
void gfx_Remove(void) {}
void gfx_setWorldSize(int w, int h, int d) { (void)w;(void)h;(void)d; }
void gfx_setViewSize(int w, int h) { (void)w;(void)h; }
void gfx_setWindowTitle(char *t) { (void)t; }
surface_t *gfx_getDIB(void) { return nact->ags.dib; }
void gfx_setPalette(SDL_Color *p, int f, int c) { (void)p;(void)f;(void)c; }
void gfx_updateArea(SDL_Rect *r, SDL_Point *p) { (void)r;(void)p; }
void gfx_updateAll(SDL_Rect *r) { (void)r; }
void gfx_warpMouse(int x, int y) { (void)x;(void)y; }
void gfx_drawRectangle(int x, int y, int w, int h, uint8_t c) { (void)x;(void)y;(void)w;(void)h;(void)c; }
void gfx_fillRectangle(int x, int y, int w, int h, uint8_t c) { (void)x;(void)y;(void)w;(void)h;(void)c; }
void gfx_fillRectangleRGB(int x, int y, int w, int h, uint8_t r, uint8_t g, uint8_t b) { (void)x;(void)y;(void)w;(void)h;(void)r;(void)g;(void)b; }
void gfx_fillCircle(int x, int y, int d, uint8_t c) { (void)x;(void)y;(void)d;(void)c; }
void gfx_drawLine(int x0, int y0, int x1, int y1, uint8_t c) { (void)x0;(void)y0;(void)x1;(void)y1;(void)c; }
void gfx_scaledCopyArea(int sx, int sy, int sw, int sh, int dx, int dy, int dw, int dh, int m) { (void)sx;(void)sy;(void)sw;(void)sh;(void)dx;(void)dy;(void)dw;(void)dh;(void)m; }
void gfx_copyAreaSP(int sx, int sy, int w, int h, int dx, int dy, uint8_t c) { (void)sx;(void)sy;(void)w;(void)h;(void)dx;(void)dy;(void)c; }
void gfx_wrapColor(int x, int y, int w, int h, uint8_t c, int r) { (void)x;(void)y;(void)w;(void)h;(void)c;(void)r; }
uint32_t gfx_getPixel(int x, int y) { (void)x;(void)y; return 0; }
void *gfx_saveRegion(int x, int y, int w, int h) { (void)x;(void)y;(void)w;(void)h; return NULL; }
void gfx_putRegion(void *p, int x, int y) { (void)p;(void)x;(void)y; }
void gfx_restoreRegion(void *p, int x, int y) { (void)p;(void)x;(void)y; }
void gfx_delRegion(void *p) { (void)p; }
SDL_Rect gfx_drawString(int x, int y, const char *s, uint8_t c, FontSpec f) { (void)x;(void)y;(void)s;(void)c;(void)f; return (SDL_Rect){0}; }
SDL_Rect gfx_drawStringMulti(int x, int y, const char *s, uint8_t c, FontSpec f, const SDL_Point *o, int n) { (void)x;(void)y;(void)s;(void)c;(void)f;(void)o;(void)n; return (SDL_Rect){0}; }
void gfx_drawImage8(cgdata *cg, int x, int y, int sc) { (void)cg;(void)x;(void)y;(void)sc; }
void gfx_drawImage16(cgdata *cg, surface_t *sf, int x, int y, int b, bool a) { (void)cg;(void)sf;(void)x;(void)y;(void)b;(void)a; }
void gfx_drawImage24(cgdata *cg, surface_t *sf, int x, int y, int b) { (void)cg;(void)sf;(void)x;(void)y;(void)b; }
void gfx_copyAreaSP16_shadow(int sx, int sy, int w, int h, int dx, int dy, int lv) { (void)sx;(void)sy;(void)w;(void)h;(void)dx;(void)dy;(void)lv; }
void gfx_copyAreaSP16_alphaLevel(int sx, int sy, int w, int h, int dx, int dy, int lv) { (void)sx;(void)sy;(void)w;(void)h;(void)dx;(void)dy;(void)lv; }
void gfx_copyAreaSP16_alphaBlend(int sx, int sy, int w, int h, int dx, int dy, int lv) { (void)sx;(void)sy;(void)w;(void)h;(void)dx;(void)dy;(void)lv; }
SDL_Rect gfx_floodFill(int x, int y, int c) { (void)x;(void)y;(void)c; return (SDL_Rect){0}; }
void gfx_copy_from_alpha(int sx, int sy, int w, int h, int dx, int dy, ALPHA_DIB_COPY_TYPE f) { (void)sx;(void)sy;(void)w;(void)h;(void)dx;(void)dy;(void)f; }
void gfx_copy_to_alpha(int sx, int sy, int w, int h, int dx, int dy, ALPHA_DIB_COPY_TYPE f) { (void)sx;(void)sy;(void)w;(void)h;(void)dx;(void)dy;(void)f; }
void gfx_updateScreen(void) {}
void gfx_setFullscreen(bool on) { (void)on; }
bool gfx_isFullscreen(void) { return false; }
void gfx_setWindowSize(int w, int h) { (void)w;(void)h; }
void event_init(void) {}
void event_remove(void) {}
void event_set_mouse_location(int x, int y) { (void)x;(void)y; }
void event_set_mouse_internal_location(int x, int y) { (void)x;(void)y; }
void cursor_init(void) {}
void cursor_reset(void) {}
void cursor_set_type(int t) { (void)t; }
void cursor_load(int no, int linkno) { (void)no;(void)linkno; }
void font_init(void) {}
void font_fini(void) {}
void font_set_antialias(bool on) { (void)on; }
bool font_get_antialias(void) { return false; }
SDL_Surface *font_render_text(FontSpec f, const char *s, SDL_Color c, bool a) { (void)f;(void)s;(void)c;(void)a; return NULL; }
void cg_init(void) {}
void cg_reset(void) {}
struct effect *effect_init(SDL_Rect *r, surface_t *o, int ox, int oy, surface_t *n, int nx, int ny, enum effect_type t) { (void)r;(void)o;(void)ox;(void)oy;(void)n;(void)nx;(void)ny;(void)t; return NULL; }
void effect_step(struct effect *e, float p) { (void)e;(void)p; }
void effect_finish(struct effect *e) { (void)e; }
void sys_error(char *fmt, ...) { (void)fmt; abort(); }
void sys_message(int lv, char *fmt, ...) { (void)lv; (void)fmt; }
uint32_t sys_get_ticks(void) { return 0; }
void sys_sleep(int msec) { (void)msec; }
int sys_getMouseInfo(SDL_Point *p, bool is_dibgeo) { (void)is_dibgeo; if (p) { p->x = 0; p->y = 0; } return 0; }
int sys_keywait(int msec, unsigned flags) { (void)msec;(void)flags; return 0; }
const uint8_t *sl_sco = NULL;
int sl_page = 0;
int sl_index = 0;
bool sl_is_s380 = false;
void alpha_uppercut(surface_t *d, int x, int y, int w, int h, int s, int t) { (void)d;(void)x;(void)y;(void)w;(void)h;(void)s;(void)t; }
void alpha_lowercut(surface_t *d, int x, int y, int w, int h, int s, int t) { (void)d;(void)x;(void)y;(void)w;(void)h;(void)s;(void)t; }
void alpha_set_level(surface_t *d, int x, int y, int w, int h, int lv) { (void)d;(void)x;(void)y;(void)w;(void)h;(void)lv; }
void alpha_copy_area(surface_t *d, int sx, int sy, int w, int h, int dx, int dy) { (void)d;(void)sx;(void)sy;(void)w;(void)h;(void)dx;(void)dy; }
void alpha_get_pixel(surface_t *d, int x, int y, uint8_t *a) { (void)d;(void)x;(void)y;*a=0; }
void alpha_set_pixels(surface_t *d, int x, int y, int w, int h, uint8_t *b, int pitch) {
    // Must NEVER be called when world_depth == 8 or dib->alpha == NULL!
    assert(d != NULL && d->alpha != NULL);
    (void)x;(void)y;(void)w;(void)h;(void)b;(void)pitch;
}
char *codeconv(CharacterEncoding tocode, CharacterEncoding fromcode, const char *s) {
    (void)tocode; (void)fromcode;
    return strdup(s);
}

int main(void) {
    SDL_Init(0);
    memset(nact, 0, sizeof(*nact));
    nact->ags.world_width = 640;
    nact->ags.world_height = 480;
    nact->ags.world_depth = 8;
    surface_t dib8 = { .width = 640, .height = 480, .sdl_surface = NULL, .alpha = NULL };
    nact->ags.dib = &dib8;

    // 1. ags_alpha_setPixel in 8-bit mode MUST NOT call alpha_set_pixels or deref NULL!
    uint8_t buf[16] = {0};
    ags_alpha_setPixel(0, 0, 4, 4, buf);

    // 2. ags_copyArea with negative dx = -5 shifts sx from 10 -> 15 and clips w from 50 -> 45!
    cap_calls = 0;
    ags_copyArea(10, 20, 50, 40, -5, 0);
    assert(cap_calls == 1);
    assert(cap_sx == 15 && cap_sy == 20 && cap_dx == 0 && cap_dy == 0 && cap_w == 45 && cap_h == 40);

    // 3. ags_copyArea with negative sx = -8 shifts dx from 30 -> 38 and clips w from 50 -> 42!
    cap_calls = 0;
    ags_copyArea(-8, -4, 50, 40, 30, 10);
    assert(cap_calls == 1);
    assert(cap_sx == 0 && cap_sy == 0 && cap_dx == 38 && cap_dy == 14 && cap_w == 42 && cap_h == 36);

    SDL_Quit();
    puts("OK");
    return 0;
}
"""
        out = _compile_and_run_c(
            harness,
            [XSYS35_SRC / "ags.c"],
            extra_cflags=_pkg_flags("sdl2", "--cflags"),
            extra_ldflags=_pkg_flags("sdl2", "--libs"),
        )
        self.assertEqual(out, "OK")

    def test_15_music_cdrom_fade_reset_and_init_bgm_maxtrk(self):
        """P1: muscd_start resets fade on same track; muscd_init_bgm sets cd_maxtrk; mus_reset resets volval."""
        harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "portab.h"
#include "music.h"
#include "music_cdrom.h"
#include "music_private.h"
#include "cdrom.h"
#include "ald_manager.h"

// Mock cdrom_bgm & cdrom_mp3
static int mock_vol = 100;
static bool mock_playing = false;
static bool mock_init(char *p) { (void)p; return true; }
static void mock_exit(void) { mock_playing = false; }
static void mock_reset(void) { mock_playing = false; mock_vol = 100; }
static bool mock_start(int trk, int loop) { (void)trk; (void)loop; mock_playing = true; return true; }
static void mock_stop(void) { mock_playing = false; }
static bool mock_getpos(cd_time *t) { if (!mock_playing) return false; t->t = 2; t->m = 0; t->s = 1; t->f = 0; return true; }
static bool mock_avail(void) { return true; }
static void mock_setvol(int lv) { mock_vol = lv; }

cdromdevice_t cdrom_bgm = { mock_init, mock_exit, mock_reset, mock_start, mock_stop, mock_getpos, mock_avail, NULL, mock_setvol };
cdromdevice_t cdrom_mp3 = { mock_init, mock_exit, mock_reset, mock_start, mock_stop, mock_getpos, mock_avail, NULL, mock_setvol };

static int fake_maxno = 15;
int ald_get_maxno(DRIFILETYPE type) { (void)type; return fake_maxno; }
bool musbgm_init(DRIFILETYPE type, int base_no) { (void)type; (void)base_no; return true; }
void musbgm_exit(void) {}
void musbgm_reset(void) {}
bool musmidi_init(void) { return false; }
void musmidi_exit(void) {}
void musmidi_reset(void) {}
bool musmidi_start(int n, int l) { (void)n;(void)l; return false; }
void musmidi_stop(void) {}
void musmidi_pause(void) {}
void musmidi_unpause(void) {}
midiplaystate musmidi_getpos(void) { midiplaystate s = {0}; return s; }
bool musmidi_setflag(int m, int i, int v) { (void)m;(void)i;(void)v; return false; }
int musmidi_getflag(int m, int i) { (void)m;(void)i; return 0; }
bool musmidi_fadestart(int t, int v, int s) { (void)t;(void)v;(void)s; return false; }
bool musmidi_fading(void) { return false; }
void musmidi_fadestop(void) {}
bool muspcm_init(int s) { (void)s; return false; }
void muspcm_exit(void) {}
void muspcm_reset(void) {}
bool muspcm_load_no(int s, int n) { (void)s;(void)n; return false; }
bool muspcm_load_mixlr(int s, int l, int r) { (void)s;(void)l;(void)r; return false; }
bool muspcm_load_data(int s, uint8_t *b, uint32_t len) { (void)s;(void)b;(void)len; return false; }
void muspcm_unload(int s) { (void)s; }
bool muspcm_start(int s, int l) { (void)s;(void)l; return false; }
void muspcm_stop(int s) { (void)s; }
void muspcm_fadeout(int s, int m) { (void)s;(void)m; }
void muspcm_pause(int s) { (void)s; }
void muspcm_unpause(int s) { (void)s; }
int muspcm_getpos(int s) { (void)s; return 0; }
void muspcm_setvol(int s, int lv) { (void)s;(void)lv; }
int muspcm_getwavelen(int s) { (void)s; return 0; }
bool muspcm_isplaying(int s) { (void)s; return false; }
void muspcm_waitend(int s) { (void)s; }
void muspcm_reapply_valance(void) {}
void musbgm_reapply_valance(void) {}
void musmidi_reapply_valance(void) {}
void sys_message(int lv, char *fmt, ...) { (void)lv; (void)fmt; }

int main(void) {
    // 1. muscd_init_bgm sets prv.cd_maxtrk!
    fake_maxno = 12;
    assert(muscd_init_bgm(DRIFILE_BGM, 2));
    assert(muscd_get_maxtrack() == 11); // 12 - 2 + 1

    // 2. muscd_start(same_track) while faded down MUST reset fade volume back to 100!
    assert(muscd_start(2, 0));
    assert(muscd_fadestart(5000, 0, 1));
    assert(muscd_fading());
    assert(muscd_start(2, 0));
    assert(!muscd_fading());
    assert(muscd_get_volume() == 100);
    assert(mock_vol == 100);

    // 3. mus_reset() resets prv.volval[0..15] back to 100!
    prv.volval[0] = 25;
    prv.volval[5] = 0;
    mus_reset();
    assert(prv.volval[0] == 100 && prv.volval[5] == 100);

    puts("OK");
    return 0;
}
"""
        out = _compile_and_run_c(
            harness,
            [XSYS35_SRC / "music.c", XSYS35_SRC / "music_cdrom.c"],
            extra_cflags=_pkg_flags("sdl2", "--cflags"),
            extra_ldflags=_pkg_flags("sdl2", "--libs"),
        )
        self.assertEqual(out, "OK")

    def test_16_cg_load_count_varref_and_reset(self):
        """P1: cg_loadCountVar uses VarRef with bounds checks, increments on cache hit, cg_reset clears cache."""
        harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <SDL.h>
#include "portab.h"
#include "system.h"
#include "nact.h"
#include "variable.h"
#include "ags.h"
#include "cg.h"
#include "ald_manager.h"

NACTINFO nact_storage;
NACTINFO *nact = &nact_storage;

// Fake CG data: valid minimal VSP-tagged buffer intercepted by stubbed vsp_check/vsp_extract
static int ald_calls = 0;
static uint8_t fake_cg_bytes[16] = { 1, 2, 3, 4 };
dridata *ald_getdata(DRIFILETYPE type, int no) {
    (void)type; (void)no;
    ald_calls++;
    dridata *d = calloc(1, sizeof(dridata));
    d->data = fake_cg_bytes;
    d->size = sizeof(fake_cg_bytes);
    return d;
}
void ald_freedata(dridata *d) { free(d); }
bool vsp_checkfmt(uint8_t *data) { (void)data; return true; }
cgdata *vsp_extract(uint8_t *data) {
    (void)data;
    cgdata *cg = calloc(1, sizeof(cgdata));
    cg->type = ALCG_VSP;
    cg->width = 4; cg->height = 4; cg->depth = 8;
    cg->pic = calloc(16, 1);
    return cg;
}
bool pms256_checkfmt(uint8_t *d) { (void)d; return false; }
bool pms64k_checkfmt(uint8_t *d) { (void)d; return false; }
bool bmp256_checkfmt(uint8_t *d) { (void)d; return false; }
bool bmp16m_checkfmt(uint8_t *d) { (void)d; return false; }
bool qnt_checkfmt(uint8_t *d) { (void)d; return false; }
bool jpeg_checkfmt(uint8_t *d) { (void)d; return false; }
bool webp_checkfmt(uint8_t *d) { (void)d; return false; }
cgdata *pms256_extract(uint8_t *d) { (void)d; return NULL; }
cgdata *pms64k_extract(uint8_t *d) { (void)d; return NULL; }
cgdata *bmp256_extract(uint8_t *d) { (void)d; return NULL; }
cgdata *bmp16m_extract(uint8_t *d) { (void)d; return NULL; }
cgdata *qnt_extract(uint8_t *d) { (void)d; return NULL; }
cgdata *jpeg_extract(uint8_t *d) { (void)d; return NULL; }
cgdata *webp_extract(uint8_t *d) { (void)d; return NULL; }
void ags_drawCg(cgdata *cg, int x, int y, int br, int sc, bool ab) { (void)cg;(void)x;(void)y;(void)br;(void)sc;(void)ab; }
void ags_updateArea(int x, int y, int w, int h) { (void)x;(void)y;(void)w;(void)h; }
void ags_setPalettes(SDL_Color *p, int s, int c) { (void)p;(void)s;(void)c; }
void ags_setPaletteToSystem(int s, int c) { (void)s;(void)c; }
void ags_alpha_setPixel(int x, int y, int w, int h, uint8_t *b) { (void)x;(void)y;(void)w;(void)h;(void)b; }
void ags_drawCgAlphaMap(cgdata *cg, int x, int y) { (void)cg;(void)x;(void)y; }
FILE *fc_open(const char *f, char m) { (void)f;(void)m; return NULL; }
void sys_exit(int c) { (void)c; abort(); }
void sys_error(char *fmt, ...) { (void)fmt; abort(); }
void sys_message(int lv, char *fmt, ...) { (void)lv; (void)fmt; }

int main(void) {
    v_init();
    cg_init();
    // Allocate a small 5-element array on page 1 (valid indices 0..4 -> cg no 0..3)
    assert(v_allocatePage(1, 5, true));
    cg_loadCountVar = (struct VarRef){ .var = 1, .page = 1, .index = 0 };
    cg_loadCountVar_valid = true;

    // Load CG 2 twice: first from ald, second from cache -> BOTH must increment varPage[1].value[3]!
    SDL_Rect info;
    cg_get_info(2, &info);
    assert(ald_calls == 1);
    assert(varPage[1].value[3] == 1);
    cg_get_info(2, &info);
    assert(ald_calls == 1); // cache hit!
    assert(varPage[1].value[3] == 2); // incremented on cache hit too!

    // OOB CG number (no=50 -> no+1 = 51 >= slice 5): MUST NOT write OOB!
    cg_get_info(50, &info);
    assert(ald_calls == 2);

    // Reallocate page 1 (simulates DC realloc that would dangle a raw vmvar_t*!) -> VarRef stays valid!
    assert(v_allocatePage(1, 100, true));
    cg_get_info(2, &info);
    assert(varPage[1].value[3] == 3);

    // cg_reset() clears cg_loadCountVar_valid AND clears cg_cache!
    cg_reset();
    assert(!cg_loadCountVar_valid);
    cg_get_info(2, &info);
    assert(ald_calls == 3); // cache was cleared by cg_reset()!

    puts("OK");
    return 0;
}
"""
        out = _compile_and_run_c(
            harness,
            [
                XSYS35_SRC / "cg.c",
                XSYS35_SRC / "cache.c",
                XSYS35_SRC / "variable.c",
                XSYS35_SRC / "utfsjis.c",
            ],
            extra_cflags=_pkg_flags("sdl2", "--cflags"),
            extra_ldflags=_pkg_flags("sdl2", "--libs"),
        )
        self.assertEqual(out, "OK")


if __name__ == "__main__":
    unittest.main()
