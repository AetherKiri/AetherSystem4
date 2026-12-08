/* Copyright (C) 2024 kichikuou <KichikuouChrome@gmail.com>
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 2 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, see <http://gnu.org/licenses/>.
 */

#include <stdlib.h>

#include "system4/ain.h"
#include "system4/string.h"

#include "hll.h"
#include "id_pool.h"
#include "vm.h"
#include "vm/heap.h"
#include "vm/page.h"

struct vm_msglog {
	int heap_slot;  // VM heap slot for backing array
	int ptr;
};

static struct page *vm_msglog_get_array(struct vm_msglog *log)
{
	if (!log || !page_index_valid(log->heap_slot))
		return NULL;
	struct page *arr = heap[log->heap_slot].page;
	if (!arr || arr->type != ARRAY_PAGE || arr->nr_vars <= 0)
		return NULL;
	return arr;
}

static struct id_pool pool;

static void vmMsgLog_Init(possibly_unused void *imainsystem)
{
	if (pool.slots)
		return;  // already initialized
	id_pool_init(&pool, ID_POOL_HANDLE_BASE);
}

static int vmMsgLog_EnumHandle(void)
{
	return id_pool_count(&pool);
}

static int vmMsgLog_Open(struct page **array)
{
	int no = id_pool_get_unused(&pool);
	struct vm_msglog *log = xcalloc(1, sizeof(struct vm_msglog));
	id_pool_set(&pool, no, log);
	log->heap_slot = -1;
	if (array && *array) {
		for (size_t i = 1; i < heap_size; i++) {
			if (heap[i].ref > 0 && heap[i].type == VM_PAGE && heap[i].page == *array) {
				log->heap_slot = (int)i;
				break;
			}
		}
	}
	log->ptr = 0;
	return no;
}

static void vmMsgLog_Close(int handle)
{
	struct vm_msglog *log = id_pool_release(&pool, handle);
	if (log)
		free(log);
}

static void vmMsgLog_ModuleFini(void)
{
	for (int i = id_pool_get_first(&pool); i >= 0; i = id_pool_get_next(&pool, i))
		vmMsgLog_Close(i);
	id_pool_delete(&pool);
}

static int vmMsgLog_Set(int handle, int msg_num)
{
	struct vm_msglog *log = id_pool_get(&pool, handle);
	struct page *arr = vm_msglog_get_array(log);
	if (!arr)
		return 0;

	if (--log->ptr < 0 || log->ptr >= arr->nr_vars)
		log->ptr = arr->nr_vars - 1;
	arr->values[log->ptr].i = msg_num;
	return 1;
}

static int vmMsgLog_Get(int handle, int index)
{
	struct vm_msglog *log = id_pool_get(&pool, handle);
	struct page *arr = vm_msglog_get_array(log);
	if (!arr)
		return -1;

	int n = arr->nr_vars;
	int i = ((index % n) + (log->ptr % n) + 2 * n) % n;
	return arr->values[i].i;
}

static struct string *vmMsgLog_MsgNumToString(int msg_num)
{
	if (msg_num < 0 || msg_num >= ain->nr_messages)
		return string_ref(&EMPTY_STRING);
	return string_ref(ain->messages[msg_num]);
}

HLL_LIBRARY(vmMsgLog,
	    HLL_EXPORT(_ModuleFini, vmMsgLog_ModuleFini),
	    HLL_EXPORT(Init, vmMsgLog_Init),
	    HLL_EXPORT(EnumHandle, vmMsgLog_EnumHandle),
	    HLL_EXPORT(Open, vmMsgLog_Open),
	    HLL_EXPORT(Close, vmMsgLog_Close),
	    HLL_EXPORT(Set, vmMsgLog_Set),
	    HLL_EXPORT(Get, vmMsgLog_Get),
	    HLL_EXPORT(MsgNumToString, vmMsgLog_MsgNumToString)
	    );
