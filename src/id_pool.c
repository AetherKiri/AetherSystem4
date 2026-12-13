/* Copyright (C) 2019 Nunuhara Cabbage <nunuhara@haniwa.technology>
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

#include <assert.h>
#include <stdlib.h>

#include "system4.h"
#include "id_pool.h"

/*
 * Generic data structure for managing a pool of objects accessed by integer IDs.
 */

#define ID_POOL_INIT_SLOTS 32
#define ID_POOL_ALLOC_HEADROOM 256

void id_pool_init(struct id_pool *pool, int base)
{
	pool->slots = xcalloc(ID_POOL_INIT_SLOTS, sizeof(void*));
	pool->nr_slots = ID_POOL_INIT_SLOTS;
	pool->base = base;
	pool->count = 0;
	pool->free_hint = 0;
}

void id_pool_delete(struct id_pool *pool)
{
	free(pool->slots);
	pool->slots = NULL;
	pool->nr_slots = 0;
	pool->count = 0;
	pool->free_hint = 0;
}

static void id_pool_realloc(struct id_pool *pool, int new_size)
{
	pool->slots = xrealloc_array(pool->slots, pool->nr_slots, new_size, sizeof(void*));
	pool->nr_slots = new_size;
}

static void *id_pool_replace(struct id_pool *pool, int index, void *data)
{
	void *old = pool->slots[index];
	pool->slots[index] = data;
	if (data && !old) {
		pool->count++;
		if (index == pool->free_hint)
			pool->free_hint++;
	} else if (!data && old) {
		pool->count--;
		if (index < pool->free_hint)
			pool->free_hint = index;
	}
	return old;
}

void *id_pool_release(struct id_pool *pool, int id)
{
	id -= pool->base;
	if (id < 0 || id >= pool->nr_slots)
		return NULL;
	return id_pool_replace(pool, id, NULL);
}

int id_pool_count(struct id_pool *pool)
{
	return pool->count;
}

int id_pool_get_unused(struct id_pool *pool)
{
	// Explicit IDs may already occupy slots at or above the hint.
	int id = pool->free_hint;
	while (id < pool->nr_slots && pool->slots[id])
		id++;
	pool->free_hint = id;
	if (id == pool->nr_slots)
		id_pool_realloc(pool, id + ID_POOL_ALLOC_HEADROOM);
	return pool->base + id;
}

int id_pool_get_first(struct id_pool *pool)
{
	for (int i = 0; i < pool->nr_slots; i++) {
		if (pool->slots[i])
			return pool->base + i;
	}
	return -1;
}

int id_pool_get_next(struct id_pool *pool, int id)
{
	id -= pool->base;
	for (int i = id + 1; i < pool->nr_slots; i++) {
		if (pool->slots[i])
			return pool->base + i;
	}
	return -1;
}

void *id_pool_get(struct id_pool *pool, int id)
{
	id -= pool->base;
	if (id < 0 || id >= pool->nr_slots)
		return NULL;
	return pool->slots[id];
}

void *id_pool_set(struct id_pool *pool, int id, void *data)
{
	id -= pool->base;
	assert(id >= 0);
	if (id >= pool->nr_slots)
		id_pool_realloc(pool, id + ID_POOL_ALLOC_HEADROOM);

	return id_pool_replace(pool, id, data);
}
