"""Check handle allocation against a simple slot array, including sparse child pools."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include "id_pool.h"

enum { N = 4096 };

static void check(struct id_pool *pool, int base, void **slots)
{
    int count = 0, free_slot = 0;
    int handle = id_pool_get_first(pool);
    for (int i = 0; i < N; i++) {
        assert(id_pool_get(pool, base + i) == slots[i]);
        if (!slots[i])
            continue;
        count++;
        assert(handle == base + i);
        handle = id_pool_get_next(pool, handle);
    }
    assert(handle == -1);
    assert(id_pool_count(pool) == count);
    while (free_slot < N && slots[free_slot])
        free_slot++;
    // A lookup does not reserve a handle.
    assert(id_pool_get_unused(pool) == base + free_slot);
    assert(id_pool_get_unused(pool) == base + free_slot);
    assert(id_pool_count(pool) == count);
}

static void exercise(struct id_pool *pool, int base)
{
    void *slots[N] = {0};
    // vmSprite child pools can start zeroed and receive an explicit ID first.
    assert(!id_pool_set(pool, base + N - 1, &slots[0]));
    slots[N - 1] = &slots[0];
    check(pool, base, slots);
    assert(!id_pool_release(pool, base - 1));
    assert(!id_pool_release(pool, base + 2*N));
    assert(!id_pool_release(pool, base));
    for (int i = 0; i < N - 1; i++) {
        int handle = id_pool_get_unused(pool);
        assert(handle == base + i);
        assert(!id_pool_set(pool, handle, &slots[i]));
        slots[i] = &slots[i];
    }
    check(pool, base, slots);

    // Replace, clear, and release differing slots out of order.
    assert(id_pool_set(pool, base + 30, pool) == slots[30]);
    slots[30] = pool;
    assert(id_pool_set(pool, base + 11, NULL) == slots[11]);
    slots[11] = NULL;
    assert(id_pool_release(pool, base + 2) == slots[2]);
    slots[2] = NULL;
    assert(!id_pool_release(pool, base + 2));
    check(pool, base, slots);
    assert(!id_pool_set(pool, base + 2, pool));
    slots[2] = pool;
    check(pool, base, slots);

    uint32_t rng = 1;
    for (int j = 0; j < 5000; j++) {
        rng = rng * 1664525u + 1013904223u;
        int i = (rng >> 8) % N;
        void *new_data = (rng & 2) ? &slots[j % N] : NULL;
        void *old = (rng & 3) == 0 ? id_pool_release(pool, base + i)
                                  : id_pool_set(pool, base + i, new_data);
        assert(old == slots[i]);
        slots[i] = new_data;
        if (j % 100 == 0)
            check(pool, base, slots);
    }
    check(pool, base, slots);
    id_pool_delete(pool);
    assert(!id_pool_count(pool));
    assert(id_pool_get_first(pool) == -1);
}

int main(void)
{
    struct id_pool pool = {0};
    exercise(&pool, 0);
    id_pool_init(&pool, ID_POOL_HANDLE_BASE);
    exercise(&pool, ID_POOL_HANDLE_BASE);
    id_pool_init(&pool, 1);
    for (int i = 1; i <= N; i++) {
        assert(id_pool_get_unused(&pool) == i);
        assert(!id_pool_set(&pool, i, &pool));
        assert(id_pool_count(&pool) == i);
    }
    id_pool_delete(&pool);
}
"""


class IdPoolTest(unittest.TestCase):
    def test_handle_order_and_count(self):
        cc = shutil.which("cc") or shutil.which("gcc")
        if not cc:
            self.skipTest("C compiler required")
        lib = ROOT / "subprojects/libsys4"
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "test.c"
            exe = Path(tmp) / "test"
            src.write_text(HARNESS, encoding="utf-8")
            subprocess.run([
                cc, "-std=gnu11", "-O2", "-Wall", "-Wextra",
                f"-I{ROOT / 'include'}", f"-I{lib / 'include'}",
                str(src), str(ROOT / "src/id_pool.c"), str(lib / "src/system.c"),
                "-o", str(exe),
            ], check=True)
            subprocess.run([str(exe)], check=True)


if __name__ == "__main__":
    unittest.main()
