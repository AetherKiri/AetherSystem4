#!/usr/bin/env python3
"""Native C regression tests for xsystem4 mixer volume & mute persistence.

Compiles the real xsystem4/src/audio_mixer.c and KiwiSoundEngine_v12.c with
minimal boundary stubs to verify DohnaDohna / System 4.x mixer volumes and mute
states persist across restarts without altering factory defaults.
"""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

XS4 = Path(__file__).resolve().parents[2]
LIBSYS4_SRC = XS4 / "subprojects/libsys4/src"
LIBSYS4_UNITS = [
    LIBSYS4_SRC / "buffer.c",
    LIBSYS4_SRC / "ex.c",
    LIBSYS4_SRC / "file.c",
    LIBSYS4_SRC / "hashtable.c",
    LIBSYS4_SRC / "string.c",
    LIBSYS4_SRC / "system.c",
    LIBSYS4_SRC / "utfsjis.c",
    LIBSYS4_SRC / "zlib.c",
]


class TestMixerPersistenceRegressions(unittest.TestCase):
    def test_dohnadohna_mixer_volume_and_mute_persist_across_restarts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            exe = tmp_path / "test_mixer_persist"
            save_dir = tmp_path / "DohnaSave"
            save_dir.mkdir()
            src = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <SDL.h>
#include <sndfile.h>

#include "system4.h"
#include "system4/ain.h"
#include "system4/archive.h"
#include "system4/ex.h"
#include "system4/file.h"
#include "system4/hashtable.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "asset_manager.h"
#include "audio.h"
#include "id_pool.h"
#include "mixer.h"
#include "xsystem4.h"
#include "hll/hll.h"

struct config config;
struct ain *ain;
bool game_rance10, game_dohnadohna, game_evenicle2, game_rance03, game_ixseal;
bool game_okusama, game_haharanman, game_night_remaster, game_tsumamigui3_jun, game_tsumamigui3_ntr;
bool game_escalayer_reboot, game_tsumamigui3, game_maman;

int SDL_InitSubSystem(Uint32 flags) { (void)flags; return 0; }
SDL_AudioDeviceID SDL_OpenAudioDevice(const char *dev, int cap, const SDL_AudioSpec *want,
                                      SDL_AudioSpec *have, int allowed) {
    (void)dev; (void)cap; (void)allowed;
    *have = *want;
    return 2;
}
void SDL_PauseAudioDevice(SDL_AudioDeviceID dev, int pause) { (void)dev; (void)pause; }
void SDL_CloseAudioDevice(SDL_AudioDeviceID dev) { (void)dev; }
void SDL_LockAudioDevice(SDL_AudioDeviceID dev) { (void)dev; }
void SDL_UnlockAudioDevice(SDL_AudioDeviceID dev) { (void)dev; }
const char *SDL_GetError(void) { return ""; }
Uint32 SDL_GetTicks(void) { return 0; }

SNDFILE *sf_open(const char *path, int mode, SF_INFO *sfinfo) {
    (void)path; (void)mode; (void)sfinfo; return NULL;
}
SNDFILE *sf_open_virtual(SF_VIRTUAL_IO *sfvirtual, int mode, SF_INFO *sfinfo, void *user_data) {
    (void)sfvirtual; (void)mode; (void)sfinfo; (void)user_data; return NULL;
}
int sf_close(SNDFILE *s) { (void)s; return 0; }
int sf_error(SNDFILE *s) { (void)s; return 0; }
const char *sf_strerror(SNDFILE *s) { (void)s; return ""; }
sf_count_t sf_seek(SNDFILE *s, sf_count_t f, int w) { (void)s; (void)f; (void)w; return 0; }
sf_count_t sf_readf_float(SNDFILE *s, float *p, sf_count_t f) { (void)s; (void)p; (void)f; return 0; }

bool asset_exists_by_name(enum asset_type t, const char *n, int *id) { (void)t; (void)n; (void)id; return false; }
struct archive_data *asset_get(enum asset_type t, int no) { (void)t; (void)no; return NULL; }
struct archive_data *asset_get_by_name(enum asset_type t, const char *n, int *id) { (void)t; (void)n; (void)id; return NULL; }
void asset_foreach_file(enum asset_type t, void (*cb)(struct archive_data*, void*), void *u) { (void)t; (void)cb; (void)u; }
void bgi_read(const char *path) { (void)path; }
struct bgi *bgi_get(int no) { (void)no; return NULL; }
void wai_load(const char *path) { (void)path; }
struct wai *wai_get(int no) { (void)no; return NULL; }
const char *display_sjis0(const char *s) { return s ? s : ""; }
char *gamedir_path_icase(const char *p) { (void)p; return NULL; }
void audio_init(void) {}
void id_pool_init(struct id_pool *p, int b) { (void)p; (void)b; }
void id_pool_delete(struct id_pool *p) { (void)p; }
int id_pool_get_first(struct id_pool *p) { (void)p; return -1; }
int id_pool_get_next(struct id_pool *p, int i) { (void)p; (void)i; return -1; }
void *id_pool_get(struct id_pool *p, int i) { (void)p; (void)i; return NULL; }
void *id_pool_set(struct id_pool *p, int i, void *d) { (void)p; (void)i; (void)d; return NULL; }
void *id_pool_release(struct id_pool *p, int i) { (void)p; (void)i; return NULL; }
void static_library_replace(struct static_library *l, const char *n, void *f) { (void)l; (void)n; (void)f; }
char *archive_basename(const char *name) { return name ? strdup(name) : NULL; }

#include "audio_mixer.c"
#include "hll/KiwiSoundEngine_v12.c"

static void teardown_mixers_for_restart(void) {
    for (int i = 0; i < nr_mixers; i++) {
        free(mixers[i].name);
        free(mixers[i].children);
    }
    free(mixers);
    mixers = master = NULL;
    nr_mixers = 0;
    audio_device = 0;
}

int main(int argc, char **argv) {
    assert(argc == 2);
    const char *save_dir = argv[1];

    memset(&config, 0, sizeof(config));
    config.default_volume = 100;
    config.save_dir = strdup(save_dir);
    game_dohnadohna = true;

    kiwi_prelink();
    assert(config.mixer_nr_channels == 9);

    // 1. Fresh launch: factory defaults loaded (80, 80, 80, 100, 80...)
    mixer_init();
    int v = -1, m = -1, def = -1;
    assert(mixer_get_volume(0, &v) && v == 80);
    assert(mixer_get_volume(1, &v) && v == 80);
    assert(mixer_get_volume(3, &v) && v == 100);
    assert(mixer_get_mute(1, &m) && m == 0);

    // 2. Simulate player adjusting Master, BGM, SE, Voice (including rapid slider drag) + muting BGM
    assert(mixer_set_volume(0, 42)); // first change flushes immediately
    assert(!atomic_load(&mixer_state_dirty));
    assert(mixer_set_volume(1, 35)); // within 250ms debounce window -> stays dirty
    assert(mixer_set_volume(1, 27));
    assert(mixer_set_volume(1, 18));
    assert(atomic_load(&mixer_state_dirty));
    mixer_flush_state(false); // still within debounce window -> still dirty
    assert(atomic_load(&mixer_state_dirty));
    // Advancing past the 250ms debounce window allows frame-tick flush to commit
    mixer_state_last_flush_ms = (mixer_state_last_flush_ms > 300) ? (mixer_state_last_flush_ms - 300) : 0;
    mixer_flush_state(false);
    assert(!atomic_load(&mixer_state_dirty));

    assert(mixer_set_volume(2, 0));
    assert(mixer_set_volume(3, 65));
    assert(atomic_load(&mixer_state_dirty));
    // Backgrounding must force-flush any debounced slider changes immediately
    mixer_set_app_backgrounded(true);
    assert(!atomic_load(&mixer_state_dirty));
    mixer_set_app_backgrounded(false);
    // Mute changes flush immediately
    assert(mixer_set_mute(1, 1));
    assert(!atomic_load(&mixer_state_dirty));

    // 3. Simulate full restart of DohnaDohna
    teardown_mixers_for_restart();
    mixer_init();

    assert(mixer_get_volume(0, &v) && v == 42);
    assert(mixer_get_volume(1, &v) && v == 18);
    assert(mixer_get_volume(2, &v) && v == 0);
    assert(mixer_get_volume(3, &v) && v == 65);
    assert(mixer_get_volume(4, &v) && v == 80);
    assert(mixer_get_mute(0, &m) && m == 0);
    assert(mixer_get_mute(1, &m) && m == 1);
    assert(mixer_get_mute(3, &m) && m == 0);

    // 4. Factory defaults reported by GetMixerDefaultVolume must remain intact for Reset to Default
    assert(kiwi_mixer_default(0, &def) && def == 80);
    assert(kiwi_mixer_default(1, &def) && def == 80);
    assert(kiwi_mixer_default(3, &def) && def == 100);

    // 5. Reset channel back to default and unmute; verify next launch loads restored defaults
    assert(mixer_set_volume(0, def)); // 100
    assert(mixer_set_mute(1, 0));
    mixer_flush_state(true);
    teardown_mixers_for_restart();
    mixer_init();
    assert(mixer_get_volume(0, &v) && v == 100);
    assert(mixer_get_mute(1, &m) && m == 0);

    // 6. Malformed lines & out-of-range values are safely ignored; valid lines still apply
    char cfg_path[1024];
    snprintf(cfg_path, sizeof(cfg_path), "%s/.alicehub-mixer.cfg", save_dir);
    FILE *fp = fopen(cfg_path, "wb");
    assert(fp);
    fprintf(fp, "# comment\nversion=1\n0=55,1\n99=10,0\n1=150,0\n2=-5,0\n3=70,2\nbadline\n4=33,0\n");
    fclose(fp);
    teardown_mixers_for_restart();
    mixer_init();
    assert(mixer_get_volume(0, &v) && v == 55);
    assert(mixer_get_mute(0, &m) && m == 1);
    assert(mixer_get_volume(1, &v) && v == 80);  // ignored 150 -> factory default
    assert(mixer_get_volume(2, &v) && v == 80);  // ignored -5 -> factory default
    assert(mixer_get_volume(3, &v) && v == 100); // ignored mute=2 -> factory default
    assert(mixer_get_volume(4, &v) && v == 33);

    // 7. Unknown future version header is ignored safely without corrupting defaults
    fp = fopen(cfg_path, "wb");
    assert(fp);
    fprintf(fp, "version=99\n0=12,1\n");
    fclose(fp);
    teardown_mixers_for_restart();
    mixer_init();
    assert(mixer_get_volume(0, &v) && v == 80);
    assert(mixer_get_mute(0, &m) && m == 0);

    // 8. NULL save_dir safely operates without crashing
    teardown_mixers_for_restart();
    free(config.save_dir);
    config.save_dir = NULL;
    mixer_init();
    assert(mixer_set_volume(0, 25));
    assert(mixer_set_mute(0, 1));
    mixer_flush_state(true);

    teardown_mixers_for_restart();
    free(mixer_state_save_dir);
    mixer_state_save_dir = NULL;
    puts("mixer persistence regression passed");
    return 0;
}
'''
            c_file = tmp_path / "test_mixer_persist.c"
            c_file.write_text(src, encoding="utf-8")

            pkg_cflags = subprocess.check_output(
                ["pkg-config", "--cflags", "sdl2", "sndfile"], text=True
            ).split()
            cmd = [
                "cc", "-std=gnu11", "-Wall", "-Wextra",
                "-Werror=implicit-function-declaration",
                "-Wno-unused-parameter", "-Wno-unused-function",
                "-Wno-sign-compare", "-Wno-type-limits",
                "-I", str(XS4 / "include"),
                "-I", str(XS4 / "src"),
                "-I", str(XS4 / "src" / "hll"),
                "-I", str(XS4 / "subprojects/libsys4/include"),
                *pkg_cflags,
                str(c_file),
                *[str(p) for p in LIBSYS4_UNITS],
                *(["-framework", "CoreFoundation"] if sys.platform == "darwin" else []),
                "-o", str(exe),
                "-lm", "-lz",
            ]

            subprocess.run(cmd, check=True)
            out = subprocess.check_output([str(exe), str(save_dir)], text=True)
            self.assertIn("mixer persistence regression passed", out)
            self.assertTrue((save_dir / ".alicehub-mixer.cfg").is_file())
            self.assertFalse((save_dir / ".alicehub-mixer.cfg.tmp").exists())


if __name__ == "__main__":
    unittest.main()
