#!/usr/bin/env python3
"""Host C regression tests for Wave 1-4 bug fixes and performance optimizations:
- libsys4 ex_table lazy hash indexes (int key, string key, column name) and ex_append invalidation
- xsystem4 HashMap O(1) swap-with-last Erase under hash collisions
- sts_mixer float voice-outer fast path equivalence vs scalar reference
"""

import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NATIVE_TEST_DIR = Path(__file__).resolve().parent
if str(NATIVE_TEST_DIR) not in sys.path:
    sys.path.insert(0, str(NATIVE_TEST_DIR))

from test_evenicle2_regressions import (
    LIBSYS4_CORE,
    _ex_block,
    _ex_pstr,
    _ex_table,
    build_extf,
    compile_and_run,
)


def _i32(v: int) -> bytes:
    return struct.pack("<i", v)


class TestAllGamesPerfAndBugRegressions(unittest.TestCase):
    def test_ex_table_hash_indexes_and_append_invalidation(self):
        # Table 1: int-indexed table with 12 columns and 32 rows (above >=8 hash threshold),
        # including duplicate keys, negative keys, INT32_MIN, and 0.
        int_fields = [(1, b"id", 1)] + [(1, f"col_{c}".encode(), 0) for c in range(1, 12)]
        int_keys = [100, -5, 0, -2147483648, 42, 42, 7, 999, 12345, -1, 100, 55] + [1000 + i for i in range(20)]
        int_rows = [[(1, _i32(k))] + [(1, _i32(idx * 10 + c)) for c in range(1, 12)] for idx, k in enumerate(int_keys)]

        # Table 2: string-indexed table with 10 columns and 20 rows (duplicates + empty string).
        str_fields = [(3, b"key", 1)] + [(1, f"scol_{c}".encode(), 0) for c in range(1, 10)]
        str_keys = [b"", b"alpha", b"beta", b"alpha", b"gamma"] + [f"item_{i}".encode() for i in range(15)]
        str_rows = [[(3, _ex_pstr(k))] + [(1, _i32(idx)) for _ in range(1, 10)] for idx, k in enumerate(str_keys)]

        # Table 3: small (<8 rows, <8 cols) linear-scan table.
        small_fields = [(1, b"sid", 1), (3, b"sname", 0)]
        small_rows = [
            [(1, _i32(10)), (3, _ex_pstr(b"ten"))],
            [(1, _i32(20)), (3, _ex_pstr(b"twenty"))],
            [(1, _i32(10)), (3, _ex_pstr(b"dup"))],
        ]

        base_extf = build_extf([
            _ex_block(b"IntTable", 4, _ex_table(int_fields, int_rows)),
            _ex_block(b"StrTable", 4, _ex_table(str_fields, str_rows)),
            _ex_block(b"SmallTable", 4, _ex_table(small_fields, small_rows)),
        ])

        # Append payload adding new rows to IntTable and StrTable (must invalidate cached hash slots).
        append_int_rows = [
            [(1, _i32(77777))] + [(1, _i32(900 + c)) for c in range(1, 12)],
            [(1, _i32(42))] + [(1, _i32(910 + c)) for c in range(1, 12)],  # duplicate of existing row 4
        ]
        append_str_rows = [
            [(3, _ex_pstr(b"omega"))] + [(1, _i32(888)) for _ in range(1, 10)],
            [(3, _ex_pstr(b"beta"))] + [(1, _i32(889)) for _ in range(1, 10)],  # duplicate of existing row 2
        ]
        append_extf = build_extf([
            _ex_block(b"IntTable", 4, _ex_table(int_fields, append_int_rows)),
            _ex_block(b"StrTable", 4, _ex_table(str_fields, append_str_rows)),
        ])

        harness = r"""
#include <assert.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include "system4/ex.h"
#include "system4/file.h"

static uint8_t *slurp(const char *path, size_t *out_len) {
    FILE *fp = fopen(path, "rb");
    assert(fp != NULL);
    fseek(fp, 0, SEEK_END);
    long n = ftell(fp);
    assert(n > 0);
    fseek(fp, 0, SEEK_SET);
    uint8_t *buf = malloc((size_t)n);
    assert(buf != NULL);
    assert(fread(buf, 1, (size_t)n, fp) == (size_t)n);
    fclose(fp);
    *out_len = (size_t)n;
    return buf;
}

int main(int argc, char **argv) {
    assert(argc == 3);
    size_t base_sz = 0, app_sz = 0;
    uint8_t *base_buf = slurp(argv[1], &base_sz);
    uint8_t *app_buf = slurp(argv[2], &app_sz);

    struct ex *base = ex_read(base_buf, base_sz);
    struct ex *app = ex_read(app_buf, app_sz);
    assert(base != NULL && app != NULL);

    struct ex_table *it = ex_get_table(base, "IntTable");
    struct ex_table *st = ex_get_table(base, "StrTable");
    struct ex_table *sm = ex_get_table(base, "SmallTable");
    assert(it && st && sm);

    // IntTable hash lookups (first match wins on duplicates)
    assert(ex_row_at_int_key(it, 100) == 0);
    assert(ex_row_at_int_key(it, -5) == 1);
    assert(ex_row_at_int_key(it, 0) == 2);
    assert(ex_row_at_int_key(it, INT32_MIN) == 3);
    assert(ex_row_at_int_key(it, 42) == 4);
    assert(ex_row_at_int_key(it, 55) == 11);
    assert(ex_row_at_int_key(it, 1019) == 31);
    assert(ex_row_at_int_key(it, 77777) == -1);
    assert(ex_row_at_int_key(it, -999999) == -1);
    assert(it->row_hash_slots != NULL);

    // Column hash lookups (>=8 cols)
    assert(ex_col_from_name(it, "id") == 0);
    assert(ex_col_from_name(it, "col_1") == 1);
    assert(ex_col_from_name(it, "col_11") == 11);
    assert(ex_col_from_name(it, "missing_col") == -1);
    assert(it->col_hash_slots != NULL);

    // StrTable hash lookups
    assert(ex_row_at_string_key(st, "") == 0);
    assert(ex_row_at_string_key(st, "alpha") == 1);
    assert(ex_row_at_string_key(st, "beta") == 2);
    assert(ex_row_at_string_key(st, "gamma") == 4);
    assert(ex_row_at_string_key(st, "item_14") == 19);
    assert(ex_row_at_string_key(st, "omega") == -1);
    assert(ex_col_from_name(st, "key") == 0);
    assert(ex_col_from_name(st, "scol_9") == 9);
    assert(st->row_hash_slots != NULL);

    // SmallTable linear path (<8 rows, <8 cols)
    assert(ex_row_at_int_key(sm, 10) == 0);
    assert(ex_row_at_int_key(sm, 20) == 1);
    assert(ex_row_at_int_key(sm, 30) == -1);
    assert(ex_col_from_name(sm, "sid") == 0);
    assert(ex_col_from_name(sm, "sname") == 1);
    assert(ex_col_from_name(sm, "nope") == -1);

    // Append rows -> must invalidate row_hash_slots and find newly appended keys
    ex_append(base, app);
    assert(ex_row_at_int_key(it, 77777) == 32);
    assert(ex_row_at_int_key(it, 42) == 4);
    assert(ex_row_at_int_key(it, INT32_MIN) == 3);
    assert(ex_row_at_string_key(st, "omega") == 20);
    assert(ex_row_at_string_key(st, "beta") == 2);
    assert(ex_row_at_string_key(st, "") == 0);

    ex_free(app);
    ex_free(base);
    free(app_buf);
    free(base_buf);
    printf("EX_TABLE_HASH_OK\n");
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            base_p = Path(tmp) / "base.ex"
            app_p = Path(tmp) / "app.ex"
            base_p.write_bytes(base_extf)
            app_p.write_bytes(append_extf)
            res = compile_and_run(
                harness,
                LIBSYS4_CORE,
                extra_flags=["-lz"],
                args=[str(base_p), str(app_p)],
            )
            self.assertIn("EX_TABLE_HASH_OK", res)

    def test_hashmap_erase_swap_with_last_integrity(self):
        # Compile the real HashMap.c core (Create/Release/Free/Add/Erase/Numof/Empty/Any/At/ModuleFini)
        # and stress Add/Erase/At/Any/Numof across hash collisions, head/middle/tail/last erases, and re-insertions.
        hashmap_src = (ROOT / "src" / "hll" / "HashMap.c").read_text(encoding="utf-8")
        core_end = hashmap_src.index("static struct page *HashMap_GetKeyList")
        fini_start = hashmap_src.index("static void HashMap_ModuleFini")
        fini_end = hashmap_src.index("HLL_LIBRARY(HashMap,")

        core_lines = []
        for line in hashmap_src[:core_end].splitlines():
            if any(h in line for h in ('"hll.h"', '"vm/heap.h"', '"vm/page.h"', '"vm/v12.h"')):
                continue
            core_lines.append(line)
        hashmap_body = "\n".join(core_lines) + "\n" + hashmap_src[fini_start:fini_end]

        harness = (
            r"""
#include <assert.h>
#include <stdio.h>
"""
            + "\n"
            + hashmap_body
            + r"""
static void verify_bucket_invariants(int id) {
    struct hashmap_obj *m = hm_get(id);
    assert(m != NULL);
    int seen = 0;
    int *visited = calloc((size_t)(m->count + 1), sizeof(int));
    for (int b = 0; b < m->nbuckets; b++) {
        for (int idx = m->buckets[b]; idx >= 0; idx = m->entries[idx].next_in_bucket) {
            assert(idx >= 0 && idx < m->count);
            assert(!visited[idx]);
            visited[idx] = 1;
            assert((int)(m->entries[idx].hash & (uint32_t)(m->nbuckets - 1)) == b);
            seen++;
        }
    }
    assert(seen == m->count);
    free(visited);
}

int main(void) {
    (void)HashMap_Free;
    (void)HashMap_ResolveAny;
    int id = HashMap_Create();
    assert(id > 0);
    assert(HashMap_Empty(id));

    enum { N = 400 };
    bool present[N];
    char buf[32];
    for (int i = 0; i < N; i++) {
        snprintf(buf, sizeof(buf), "k_%04d", i);
        struct string *s = make_string(buf, (unsigned)strlen(buf));
        assert(HashMap_Add(id, s, i * 17 + 3));
        assert(!HashMap_Add(id, s, 999));  // duplicate add must return false
        free_string(s);
        present[i] = true;
    }
    verify_bucket_invariants(id);

    // Erase in pseudo-random order (covers head/middle/tail of collision chains and idx==last & idx!=last)
    int step = 0;
    for (int round = 0; round < N; round++) {
        int target = (round * 131 + 17) % N;
        snprintf(buf, sizeof(buf), "k_%04d", target);
        struct string *s = make_string(buf, (unsigned)strlen(buf));
        HashMap_Erase(id, s);
        present[target] = false;
        assert(!HashMap_Any2(id, s));
        // Double erase must be a safe no-op
        HashMap_Erase(id, s);
        free_string(s);

        if ((++step % 25) == 0 || round == N - 1) {
            verify_bucket_invariants(id);
            int expected_count = 0;
            for (int j = 0; j < N; j++) {
                snprintf(buf, sizeof(buf), "k_%04d", j);
                struct string *ks = make_string(buf, (unsigned)strlen(buf));
                int val = -1;
                bool ok = HashMap_At(id, ks, &val);
                if (present[j]) {
                    assert(ok && val == j * 17 + 3);
                    expected_count++;
                } else {
                    assert(!ok);
                }
                free_string(ks);
            }
            assert(HashMap_Numof(id) == expected_count);
        }
    }

    assert(HashMap_Empty(id));
    // Re-insert after full drain and erase single-element map
    struct string *only = make_string("sole_key", 8);
    assert(HashMap_Add(id, only, 12345));
    int v = 0;
    assert(HashMap_At(id, only, &v) && v == 12345);
    HashMap_Erase(id, only);
    assert(HashMap_Empty(id));
    free_string(only);

    HashMap_ModuleFini();
    printf("HASHMAP_ERASE_OK\n");
    return 0;
}
"""
        )
        res = compile_and_run(harness, LIBSYS4_CORE, extra_flags=["-lz"])
        self.assertIn("HASHMAP_ERASE_OK", res)

    def test_sts_mixer_float_fast_path_equivalence(self):
        harness = r"""
#include <assert.h>
#include <math.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define STS_MIXER_IMPLEMENTATION
#include "sts_mixer.h"

/* Scalar reference mirroring the original sample-outer sts_mixer_mix_audio loop */
static void ref_mix_audio_float(sts_mixer_t *mixer, float *out_float, unsigned int samples) {
    float advance = 1.0f / (float)mixer->frequency;
    for (unsigned int s = 0; s < samples; ++s) {
        float left = 0.0f, right = 0.0f;
        for (unsigned int i = 0; i < mixer->voice_count; ++i) {
            sts_mixer_voice_t *voice = &mixer->voices[i];
            if (voice->state == STS_MIXER_VOICE_PLAYING) {
                unsigned int position = (unsigned int)(int)voice->position;
                if (position < voice->sample->length) {
                    float sample = sts_mixer__clamp_sample(sts_mixer__get_sample(voice->sample, position) * voice->gain);
                    left += sts_mixer__clamp_sample(sample * (0.5f - voice->pan));
                    right += sts_mixer__clamp_sample(sample * (0.5f + voice->pan));
                    voice->position += (float)voice->sample->frequency * advance * voice->pitch;
                } else {
                    sts_mixer__reset_voice(mixer, (int)i);
                }
            } else if (voice->state == STS_MIXER_VOICE_STREAMING) {
                int status = 1;
                unsigned int position = ((unsigned int)(int)voice->position) * 2;
                if (position + 1 >= voice->stream->sample.length) {
                    status = voice->stream->callback(&voice->stream->sample, voice->stream->userdata);
                    voice->position = 0.0f;
                    position = 0;
                }
                if (status == STS_STREAM_COMPLETE || voice->stream->sample.length < 2) {
                    sts_mixer_stop_voice(mixer, (int)i);
                } else {
                    left += sts_mixer__clamp_sample(sts_mixer__get_sample(&voice->stream->sample, position) * voice->gain);
                    right += sts_mixer__clamp_sample(sts_mixer__get_sample(&voice->stream->sample, position + 1) * voice->gain);
                    voice->position += (float)voice->stream->sample.frequency * advance;
                }
            }
        }
        *out_float++ = sts_mixer__clamp_sample(left * mixer->gain);
        *out_float++ = sts_mixer__clamp_sample(right * mixer->gain);
    }
}

typedef struct {
    float chunks[3][128]; /* 64 stereo frames per chunk */
    int chunk_idx;
    int max_chunks;
    sts_mixer_t *mixer;
    int voice_id;
    bool fade_on_refill;
} StreamState;

static int test_stream_cb(sts_mixer_sample_t *sample, void *ud) {
    StreamState *st = (StreamState *)ud;
    if (st->chunk_idx >= st->max_chunks)
        return STS_STREAM_COMPLETE;
    if (st->fade_on_refill && st->voice_id >= 0) {
        st->mixer->voices[st->voice_id].gain *= 0.5f;
    }
    sample->data = st->chunks[st->chunk_idx];
    sample->length = 128;
    st->chunk_idx++;
    return STS_STREAM_CONTINUE;
}

static int odd_length_cb(sts_mixer_sample_t *sample, void *ud) {
    (void)ud;
    static float one = 0.25f;
    sample->data = &one;
    sample->length = 1; /* malformed odd stereo sample count */
    return STS_STREAM_CONTINUE;
}

static void fill_chunks(StreamState *st, float phase) {
    for (int c = 0; c < 3; c++) {
        for (int i = 0; i < 128; i++) {
            st->chunks[c][i] = 0.45f * sinf((float)(c * 128 + i) * 0.13f + phase);
        }
    }
}

int main(void) {
    /* 1. Zero active voices fast path must zero the output buffer */
    sts_mixer_t m_empty;
    sts_mixer_init(&m_empty, 44100, STS_MIXER_SAMPLE_FORMAT_FLOAT);
    float buf_empty[64];
    for (int i = 0; i < 64; i++) buf_empty[i] = 1.23f;
    sts_mixer_mix_audio(&m_empty, buf_empty, 32);
    for (int i = 0; i < 64; i++) assert(buf_empty[i] == 0.0f);

    /* 2. Malformed odd length==1 stereo stream stops cleanly without hanging or OOB read */
    sts_mixer_t m_odd;
    sts_mixer_init(&m_odd, 44100, STS_MIXER_SAMPLE_FORMAT_FLOAT);
    sts_mixer_stream_t s_odd = {
        .userdata = NULL, .callback = odd_length_cb,
        .sample = {.length = 0, .frequency = 44100, .audio_format = STS_MIXER_SAMPLE_FORMAT_FLOAT, .data = NULL},
    };
    assert(sts_mixer_play_stream(&m_odd, &s_odd, 1.0f) >= 0);
    sts_mixer_mix_audio(&m_odd, buf_empty, 16);
    assert(sts_mixer_get_active_voices(&m_odd) == 0);

    /* 3. Combined 1:1 float stream (with gain change in callback), resampled float stream,
     *    and 16-bit mono sample with pitch & pan -> compare fast path vs scalar reference. */
    sts_mixer_t m_fast, m_ref;
    sts_mixer_init(&m_fast, 44100, STS_MIXER_SAMPLE_FORMAT_FLOAT);
    sts_mixer_init(&m_ref, 44100, STS_MIXER_SAMPLE_FORMAT_FLOAT);
    m_fast.gain = m_ref.gain = 0.85f;

    StreamState st1_fast = {.max_chunks = 3, .mixer = &m_fast, .voice_id = -1, .fade_on_refill = true};
    StreamState st1_ref  = {.max_chunks = 3, .mixer = &m_ref,  .voice_id = -1, .fade_on_refill = true};
    fill_chunks(&st1_fast, 0.0f);
    fill_chunks(&st1_ref, 0.0f);

    sts_mixer_stream_t s1_fast = {
        .userdata = &st1_fast, .callback = test_stream_cb,
        .sample = {.length = 0, .frequency = 44100, .audio_format = STS_MIXER_SAMPLE_FORMAT_FLOAT, .data = NULL},
    };
    sts_mixer_stream_t s1_ref = s1_fast;
    s1_ref.userdata = &st1_ref;

    StreamState st2_fast = {.max_chunks = 3, .mixer = &m_fast, .voice_id = -1, .fade_on_refill = false};
    StreamState st2_ref  = {.max_chunks = 3, .mixer = &m_ref,  .voice_id = -1, .fade_on_refill = false};
    fill_chunks(&st2_fast, 1.7f);
    fill_chunks(&st2_ref, 1.7f);

    sts_mixer_stream_t s2_fast = {
        .userdata = &st2_fast, .callback = test_stream_cb,
        .sample = {.length = 0, .frequency = 22050, .audio_format = STS_MIXER_SAMPLE_FORMAT_FLOAT, .data = NULL},
    };
    sts_mixer_stream_t s2_ref = s2_fast;
    s2_ref.userdata = &st2_ref;

    short pcm16[200];
    for (int i = 0; i < 200; i++) pcm16[i] = (short)(sinf((float)i * 0.21f) * 20000.0f);
    sts_mixer_sample_t samp = {
        .length = 200, .frequency = 48000, .audio_format = STS_MIXER_SAMPLE_FORMAT_16, .data = pcm16,
    };

    st1_fast.voice_id = sts_mixer_play_stream(&m_fast, &s1_fast, 0.9f);
    st1_ref.voice_id  = sts_mixer_play_stream(&m_ref,  &s1_ref,  0.9f);
    assert(sts_mixer_play_stream(&m_fast, &s2_fast, 0.6f) >= 0);
    assert(sts_mixer_play_stream(&m_ref,  &s2_ref,  0.6f) >= 0);
    assert(sts_mixer_play_sample(&m_fast, &samp, 0.7f, 1.1f, -0.3f) >= 0);
    assert(sts_mixer_play_sample(&m_ref,  &samp, 0.7f, 1.1f, -0.3f) >= 0);

    float out_fast[512];
    float out_ref[512];
    for (int block = 0; block < 4; block++) {
        sts_mixer_mix_audio(&m_fast, out_fast, 100);
        ref_mix_audio_float(&m_ref, out_ref, 100);
        for (int i = 0; i < 200; i++) {
            float diff = fabsf(out_fast[i] - out_ref[i]);
            assert(diff < 1e-5f);
        }
    }
    assert(sts_mixer_get_active_voices(&m_fast) == sts_mixer_get_active_voices(&m_ref));

    printf("STS_MIXER_FLOAT_OK\n");
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            src_file = Path(tmp) / "test_sts_mixer.c"
            exe_file = Path(tmp) / "test_sts_mixer"
            src_file.write_text(harness, encoding="utf-8")
            subprocess.run(
                [
                    "cc", "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror",
                    "-I", str(ROOT / "include"),
                    str(src_file), "-lm", "-o", str(exe_file),
                ],
                check=True,
            )
            out = subprocess.check_output([str(exe_file)], text=True)
            self.assertIn("STS_MIXER_FLOAT_OK", out)


if __name__ == "__main__":
    unittest.main()
