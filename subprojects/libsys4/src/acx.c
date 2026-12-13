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

#include <stdio.h>
#include <string.h>
#include <assert.h>

#include "system4.h"
#include "system4/acx.h"
#include "system4/file.h"
#include "system4/string.h"
#include "system4/zlib.h"
#include "little_endian.h"

static struct acx *acx_read(const uint8_t *data_raw, size_t raw_size,
		struct string*(*conv)(const char*,size_t))
{
	if (!data_raw || raw_size < 8)
		return NULL;
	int32_t nr_columns = (int32_t)LittleEndian_getDW(data_raw, 0);
	if (nr_columns < 0 || (size_t)nr_columns > (raw_size - 8) / 4)
		return NULL;
	size_t header_size = 8 + (size_t)nr_columns * 4;
	int32_t nr_lines = (int32_t)LittleEndian_getDW(data_raw, 4 + (size_t)nr_columns * 4);
	if (nr_lines < 0)
		return NULL;
	if (nr_columns > 0 && (size_t)nr_lines > (SIZE_MAX / sizeof(union acx_value)) / (size_t)nr_columns)
		return NULL;
	const uint8_t *data = data_raw + header_size;
	size_t data_len = raw_size - header_size;

	struct acx *acx = xcalloc(1, sizeof(struct acx));
	acx->nr_columns = nr_columns;
	acx->nr_lines = nr_lines;
	acx->column_types = nr_columns > 0 ? xcalloc((size_t)nr_columns, sizeof(int32_t)) : NULL;
	for (int i = 0; i < acx->nr_columns; i++) {
		acx->column_types[i] = (int32_t)LittleEndian_getDW(data_raw, 4 + (size_t)i * 4);
		if (acx->column_types[i] != ACX_INT && acx->column_types[i] != ACX_STRING)
			WARNING("Column %d has unknown type (%d)", i, acx->column_types[i]);
	}

	size_t total_cells = (size_t)acx->nr_lines * (size_t)acx->nr_columns;
	acx->lines = total_cells > 0 ? xcalloc(total_cells, sizeof(union acx_value)) : NULL;
	size_t ptr = 0;
	for (int line = 0; line < acx->nr_lines; line++) {
		for (int col = 0; col < acx->nr_columns; col++) {
			size_t idx = (size_t)line * (size_t)acx->nr_columns + (size_t)col;
			if (acx->column_types[col] == ACX_STRING) {
				const uint8_t *nul = ptr < data_len
					? memchr(data + ptr, '\0', data_len - ptr) : NULL;
				if (!nul) {
					acx_free(acx);
					return NULL;
				}
				size_t slen = (size_t)(nul - (data + ptr));
				acx->lines[idx].s = conv((const char *)(data + ptr), slen);
				ptr += slen + 1;
			} else {
				if (ptr + 4 > data_len) {
					acx_free(acx);
					return NULL;
				}
				acx->lines[idx].i = (int32_t)LittleEndian_getDW(data, ptr);
				ptr += 4;
			}
		}
	}

	return acx;
}

struct acx *acx_load_conv(const char *path, int *error, struct string*(*conv)(const char*,size_t))
{
	size_t len = 0;
	uint8_t *buf = file_read(path, &len);

	// read file
	if (!buf) {
		if (error) *error = ACX_ERROR_FILE;
		return NULL;
	}

	// check header & magic
	if (len < 16 || memcmp(buf, "ACX\0\0\0\0", 8) != 0) {
		free(buf);
		if (error) *error = ACX_ERROR_INVALID;
		return NULL;
	}

	// decompress
	uint32_t compressed_size = LittleEndian_getDW(buf, 8);
	uint32_t size = LittleEndian_getDW(buf, 12);
	if (compressed_size > len - 16 || size < 8 || size > (64u * 1024u * 1024u)) {
		free(buf);
		if (error) *error = ACX_ERROR_INVALID;
		return NULL;
	}
	uint8_t *data_raw = xmalloc(size);

	if (!zlib_decompress_exact(data_raw, size, buf + 16, compressed_size)) {
		WARNING("ACXLoader.Load: uncompress failed");
		free(buf);
		free(data_raw);
		if (error) *error = ACX_ERROR_INVALID;
		return NULL;
	}

	// read data
	struct acx *acx = acx_read(data_raw, size, conv);
	free(buf);
	free(data_raw);
	if (acx) {
		if (error) *error = ACX_SUCCESS;
	} else {
		if (error) *error = ACX_ERROR_INVALID;
	}
	return acx;
}

struct acx *acx_load(const char *path, int *error)
{
	return acx_load_conv(path, error, make_string);
}

void acx_free(struct acx *acx)
{
	if (!acx)
		return;

	if (acx->lines && acx->column_types) {
		for (int col = 0; col < acx->nr_columns; col++) {
			if (acx->column_types[col] != ACX_STRING)
				continue;
			for (int line = 0; line < acx->nr_lines; line++) {
				struct string *s = acx->lines[(size_t)line * (size_t)acx->nr_columns + (size_t)col].s;
				if (s)
					free_string(s);
			}
		}
	}
	free(acx->lines);
	free(acx->column_types);
	free(acx);
}

int acx_nr_lines(struct acx *acx)
{
	return acx->nr_lines;
}

int acx_nr_columns(struct acx *acx)
{
	return acx->nr_columns;
}

enum acx_column_type acx_column_type(struct acx *acx, int col)
{
	assert(col >= 0);
	assert(col < acx->nr_columns);
	return acx->column_types[col];
}

int acx_get_int(struct acx *acx, int line, int col)
{
	assert(line >= 0);
	assert(line < acx->nr_lines);
	assert(col >= 0);
	assert(col < acx->nr_columns);
	return acx->lines[line*acx->nr_columns + col].i;
}

struct string *acx_get_string(struct acx *acx, int line, int col)
{
	assert(line >= 0);
	assert(line < acx->nr_lines);
	assert(col >= 0);
	assert(col < acx->nr_columns);
	return acx->lines[line*acx->nr_columns + col].s;
}
