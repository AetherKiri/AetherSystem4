"""Exercise AIN v12/v14 array growth with the real page cache and heap."""

import unittest

from test_haharanman_regressions import LIBSYS4_CORE, compile_and_run
from test_vm_reign_regressions import extract_function


def harness():
    functions = "\n".join(extract_function("src/vm_v12.c", name) for name in (
        "type_stride", "element_type", "v12_array_length", "v12_array_new",
        "resize_array_mode", "resize_array", "erase_elements_range", "insert_element",
    ))
    return r'''
#include <assert.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "system4.h"
#include "system4/ain.h"
#include "system4/string.h"
#include "vm.h"
#include "vm/heap.h"
#include "vm/page.h"

struct ain *ain;
size_t instr_ptr;
int32_t stack_ptr;
union vm_value *stack;
int vm_capture_environment(int fno) { return -1; }
void vm_delegate_on_remove(struct page *page, int index) {}
void vm_call(int fno, int slot) { abort(); }
void vm_v12_init(void) {}
void vm_v12_fini(void) {}
void _vm_error(const char *fmt, ...) { abort(); }
const char *display_sjis0(const char *s) { return s; }
bool vm_string_equal_gbk(const struct string *a, const struct string *b) { return !strcmp(a->text, b->text); }
union vm_value vm_copy(union vm_value v, enum ain_data_type type) {
    assert(type == AIN_INT);
    return v;
}

#include "heap.c"
#include "page.c"

''' + functions + r'''

int main(void)
{
    enum { N = 8192 };
    struct ain program = { .version = 14 };
    ain = &program;
    heap_init();
    const struct ain_type integer = { .data = AIN_INT };
    int slot = heap_alloc_page(v12_array_new(&integer, 0, false));
    int moves = 0;
    for (int i = 0; i < N; i++) {
        uintptr_t before = (uintptr_t)heap_get_page(slot);
        union vm_value value = { .i = i + 1 };
        insert_element(slot, i, &value);
        struct page *p = heap_get_page(slot);
        moves += before != (uintptr_t)p;
        assert(v12_array_length(p) == i + 1);
    }
    assert(moves < 32);
    for (int i = 0; i < N; i++)
        assert(heap_get_page(slot)->values[i].i == i + 1);

    // A copy must own its own storage and be safe to grow independently.
    int duplicate = heap_alloc_page(copy_page(heap_get_page(slot)));
    resize_array(duplicate, N + 1);
    assert(heap_get_page(duplicate)->values[N].i == 0);
    assert(v12_array_length(heap_get_page(slot)) == N);
    heap_unref(duplicate);

    // Erasing shifts the live prefix. Reused slots must be initialized again.
    erase_elements_range(slot, 1, 4);
    assert(heap_get_page(slot)->values[1].i == 6);
    resize_array(slot, N);
    for (int i = N - 4; i < N; i++)
        assert(heap_get_page(slot)->values[i].i == 0);
    moves = 0;
    for (int i = N; i > 0; i--) {
        uintptr_t before = (uintptr_t)heap_get_page(slot);
        resize_array(slot, i - 1);
        moves += before != (uintptr_t)heap_get_page(slot);
        assert(v12_array_length(heap_get_page(slot)) == i - 1);
    }
    assert(moves < 32);
    heap_unref(slot);

    // A large array reduced to one live element must not be retained in the
    // single-slot cache, nor can a cached page blindly inherit its old length.
    slot = heap_alloc_page(v12_array_new(&integer, N, false));
    erase_elements_range(slot, 1, N - 1);
    unsigned cached = page_cache[0].cached;
    heap_unref(slot);
    assert(page_cache[0].cached == cached);

    // An optional interface takes three slots. Growing must not duplicate its
    // reference, and every PopBack must drop exactly one live reference.
    struct ain_type iface = { .data = AIN_IFACE };
    struct ain_type optional = { .data = AIN_OPTION, .array_type = &iface };
    int object = heap_alloc_page(v12_array_new(&integer, 0, false));
    slot = heap_alloc_page(v12_array_new(&optional, 0, false));
    for (int i = 0; i < 128; i++) {
        resize_array(slot, i + 1);
        union vm_value *v = &heap_get_page(slot)->values[i * 3];
        assert(v[0].i == -1 && v[1].i == -1 && v[2].i == 1);
        heap_ref(object);
        v[0].i = object;
        v[1].i = i;
        v[2].i = 0;
    }
    for (int i = 127; i >= 0; i--) {
        assert(heap_get_page(slot)->values[3 * i + 1].i == i);
        resize_array(slot, i);
        assert(heap[object].ref == i + 1);
    }
    heap_unref(slot);
    heap_unref(object);

    struct page *p = v12_array_new(&integer, 0, false);
    for (int i = 0; i < N; i++)
        p = array_pushback(p, vm_int(i), AIN_ARRAY_INT, -1);
    assert(v12_array_length(p) == N);
    for (int i = 0; i < N; i++) assert(p->values[i].i == i);
    free_page(p);
    free(heap);
    heap = NULL;
    puts("OK");
    return 0;
}
'''


class VmArrayGrowthTests(unittest.TestCase):
    def test_repeated_growth_shrink_copy_and_cache(self):
        result = compile_and_run(harness(), LIBSYS4_CORE, ["-lz", "-lm"], use_asan=True)
        self.assertEqual(result.strip(), "OK")


if __name__ == "__main__":
    unittest.main()
