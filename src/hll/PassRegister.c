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
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include "cJSON.h"

#include "system4.h"
#include "system4/buffer.h"
#include "system4/little_endian.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "system4/file.h"
#include "system4/zlib.h"

#include "hll.h"
#include "savedata.h"
#include "xsystem4.h"

/*
 * Special SaveData API for savings sets of integers and strings
 * (e.g. unlocked CGs).
 *
 * The data is stored in a file with the following format:
 *
 * struct psr_file {
 *     char     magic[4];               // "PSR\0"
 *     uint32_t version;                // must be 0
 *     uint32_t raw_size;               // size of the uncompressed data
 *     uint32_t compressed_size;        // size of the compressed data
 *     uint8_t  data[compressed_size];  // ZLIB-compressed data
 * };
 *
 * The uncompressed data is a structure of the following form:
 *
 * struct psr_data {
 *     uint32_t nr_integers;
 *     int32_t  integers[nr_integers];
 *     uint32_t nr_strings;
 *     char     strings[nr_strings][?];  // null-terminated strings
 * };
 */

#define PSR_HEADER_SIZE 16

struct passregister {
	char *filename;
	size_t nr_integers;
	int *integers;
	size_t nr_strings;
	char **strings;
	bool dirty;
};

static size_t nr_registers = 0;
static struct passregister *registers = NULL;
static int passregister_batch_depth = 0;

static int compare_int(const void *a, const void *b) {
    int ia = *(const int*)a;
    int ib = *(const int*)b;
    return (ia > ib) - (ia < ib);
}

static int compare_string(const void *a, const void *b) {
    return strcmp(*(const char **)a, *(const char **)b);
}

static void free_register_entries(struct passregister *reg)
{
	free(reg->integers);
	for (size_t i = 0; i < reg->nr_strings; i++) {
		free(reg->strings[i]);
	}
	free(reg->strings);
	reg->integers = NULL;
	reg->strings = NULL;
	reg->nr_integers = 0;
	reg->nr_strings = 0;
}

static bool write_register(unsigned handle)
{
	struct passregister *reg = registers + handle;

	char *tmp_path = NULL;
	FILE *f = atomic_save_open(reg->filename, "wb", &tmp_path);
	if (!f) {
		WARNING("Failed to open PassRegister file: %s: %s", display_utf0(reg->filename), strerror(errno));
		return false;
	}

	struct buffer buf;
	buffer_init(&buf, NULL, 0);
	buffer_write_int32(&buf, reg->nr_integers);
	for (size_t i = 0; i < reg->nr_integers; i++) {
		buffer_write_int32(&buf, reg->integers[i]);
	}
	buffer_write_int32(&buf, reg->nr_strings);
	for (size_t i = 0; i < reg->nr_strings; i++) {
		buffer_write_cstringz(&buf, reg->strings[i]);
	}

	size_t raw_size = buf.index;
	size_t compressed_size = zlib_compress_bound(raw_size);
	uint8_t *compressed = xmalloc(compressed_size);
	compressed_size = zlib_compress(compressed, compressed_size, buf.buf,
			raw_size, ZLIB_BEST_COMPRESSION);
	if (!compressed_size) {
		WARNING("Failed to compress PassRegister file: %s", display_utf0(reg->filename));
		free(compressed);
		free(buf.buf);
		atomic_save_abort(f, tmp_path);
		return false;
	}
	uint8_t header[PSR_HEADER_SIZE] = {'P', 'S', 'R', 0, 0, 0, 0, 0};
	LittleEndian_putDW(header, 8, raw_size);
	LittleEndian_putDW(header, 12, compressed_size);
	bool write_ok = fwrite(header, sizeof(header), 1, f) == 1
		&& fwrite(compressed, compressed_size, 1, f) == 1;
	free(compressed);
	free(buf.buf);
	if (!write_ok) {
		WARNING("Failed to write PassRegister file: %s: %s", display_utf0(reg->filename), strerror(errno));
		atomic_save_abort(f, tmp_path);
		return false;
	}
	if (!atomic_save_commit(f, reg->filename, tmp_path, false)) {
		WARNING("Error writing to save file: %s: %s", display_utf0(reg->filename), strerror(errno));
		return false;
	}
	return true;
}

static void maybe_write_register(unsigned handle)
{
	registers[handle].dirty = true;
	if (passregister_batch_depth > 0)
		return;
	if (write_register(handle))
		registers[handle].dirty = false;
}

void passregister_set_batch(bool enabled)
{
	if (enabled) {
		passregister_batch_depth++;
		return;
	}
	if (passregister_batch_depth > 0)
		passregister_batch_depth--;
	if (passregister_batch_depth > 0)
		return;
	for (size_t i = 0; i < nr_registers; i++) {
		if (registers[i].dirty && registers[i].filename) {
			if (write_register((unsigned)i))
				registers[i].dirty = false;
		}
	}
}

static void read_register_psr(struct passregister *reg, uint8_t *data, size_t data_len)
{
	if (data_len < PSR_HEADER_SIZE) {
		WARNING("Broken PassRegister file");
		return;
	}
	int version = LittleEndian_getDW(data, 4);
	if (version != 0) {
		WARNING("Unexpected PassRegister version %d", version);
		return;
	}
	size_t raw_size = LittleEndian_getDW(data, 8);
	size_t compressed_size = LittleEndian_getDW(data, 12);
	if (compressed_size > data_len - PSR_HEADER_SIZE) {
		WARNING("Broken PassRegister file");
		return;
	}
	if (raw_size == 0) {
		return;
	}
	uint8_t *raw = xmalloc(raw_size);
	if (!zlib_decompress_exact(raw, raw_size, data + PSR_HEADER_SIZE, compressed_size)) {
		WARNING("PassRegister: failed to uncompress");
		free(raw);
		return;
	}
	if (raw_size < 8) {
		WARNING("Broken PassRegister payload");
		free(raw);
		return;
	}

	struct buffer buf;
	buffer_init(&buf, raw, raw_size);
	uint32_t nr_ints = (uint32_t)buffer_read_int32(&buf);
	if ((size_t)nr_ints > (raw_size - buf.index) / 4) {
		WARNING("Broken PassRegister integer count");
		free(raw);
		return;
	}
	reg->nr_integers = nr_ints;
	reg->integers = reg->nr_integers ? xcalloc(reg->nr_integers, sizeof(int)) : NULL;
	for (size_t i = 0; i < reg->nr_integers; i++) {
		reg->integers[i] = buffer_read_int32(&buf);
	}
	if (buf.index + 4 > raw_size) {
		WARNING("Broken PassRegister string section");
		free_register_entries(reg);
		free(raw);
		return;
	}
	uint32_t nr_strs = (uint32_t)buffer_read_int32(&buf);
	if ((size_t)nr_strs > raw_size - buf.index) {
		WARNING("Broken PassRegister string count");
		free_register_entries(reg);
		free(raw);
		return;
	}
	reg->nr_strings = nr_strs;
	reg->strings = reg->nr_strings ? xcalloc(reg->nr_strings, sizeof(char*)) : NULL;
	for (size_t i = 0; i < reg->nr_strings; i++) {
		if (buf.index >= raw_size || !memchr(buf.buf + buf.index, 0, raw_size - buf.index)) {
			WARNING("Broken PassRegister string entry");
			reg->nr_strings = i;
			free_register_entries(reg);
			free(raw);
			return;
		}
		reg->strings[i] = strdup(buffer_skip_string(&buf));
	}

	free(raw);
}

static void read_register_json(struct passregister *reg, char *data)
{
	// parse/validate JSON data
	cJSON *obj = cJSON_Parse(data);
	if (!cJSON_IsObject(obj)) {
		WARNING("Broken PassRegister JSON file");
		cJSON_Delete(obj);
		return;
	}
	cJSON *integers = cJSON_GetObjectItem(obj, "integers");
	cJSON *strings = cJSON_GetObjectItem(obj, "strings");
	if (!cJSON_IsArray(integers) || !cJSON_IsArray(strings)) {
		WARNING("Broken PassRegister JSON structure");
		cJSON_Delete(obj);
		return;
	}

	reg->nr_integers = cJSON_GetArraySize(integers);
	reg->integers = reg->nr_integers ? xcalloc(reg->nr_integers, sizeof(int)) : NULL;
	for (size_t i = 0; i < reg->nr_integers; i++) {
		cJSON *value = cJSON_GetArrayItem(integers, i);
		if (!cJSON_IsNumber(value)) {
			WARNING("Broken PassRegister JSON integer");
			free_register_entries(reg);
			cJSON_Delete(obj);
			return;
		}
		reg->integers[i] = value->valueint;
	}
	reg->nr_strings = cJSON_GetArraySize(strings);
	reg->strings = reg->nr_strings ? xcalloc(reg->nr_strings, sizeof(char*)) : NULL;
	for (size_t i = 0; i < reg->nr_strings; i++) {
		cJSON *value = cJSON_GetArrayItem(strings, i);
		if (!cJSON_IsString(value)) {
			WARNING("Broken PassRegister JSON string");
			reg->nr_strings = i;
			free_register_entries(reg);
			cJSON_Delete(obj);
			return;
		}
		reg->strings[i] = strdup(cJSON_GetStringValue(value));
	}

	cJSON_Delete(obj);
}

static void read_register(unsigned handle, const char *filename)
{
	struct passregister *reg = registers + handle;
	free_register_entries(reg);
	reg->dirty = false;
	free(reg->filename);
	reg->filename = savedir_path(filename);

	size_t data_len;
	char *data = file_read(reg->filename, &data_len);
	if (!data)
		return;
	if (data_len >= 4 && !memcmp(data, "PSR", 4)) {
		read_register_psr(reg, (uint8_t *)data, data_len);
	} else {
		// JSON format created by old versions of xsystem4
		read_register_json(reg, data);
	}
	free(data);

	// Normalize UTF-8 PassRegister files (e.g. Official CHS PC saves) to active VM encoding
	// before sorting so binary search matches in O(log N) and save-back stays consistent.
	if (reg->nr_strings > 0) {
		size_t utf8_ok = 0, utf8_fail = 0;
		for (size_t i = 0; i < reg->nr_strings && (utf8_ok + utf8_fail) < 64; i++) {
			const char *s = reg->strings[i];
			if (!s || !s[0])
				continue;
			bool has_non_ascii = false;
			for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
				if (*p >= 0x80) { has_non_ascii = true; break; }
			}
			if (!has_non_ascii)
				continue;
			if (save_text_looks_like_utf8_cjk(s, strlen(s)))
				utf8_ok++;
			else
				utf8_fail++;
		}
		if (utf8_ok > 0 && utf8_fail == 0) {
			for (size_t i = 0; i < reg->nr_strings; i++) {
				const char *s = reg->strings[i];
				if (!s || !s[0])
					continue;
				size_t slen = strlen(s);
				if (save_is_strict_utf8(s, slen)) {
					char *conv = save_transcode_utf8_to_cstr(s, slen, sys4_text_is_gbk, NULL);
					free(reg->strings[i]);
					reg->strings[i] = conv;
				}
			}
		}
	}

	// Make sure the arrays are sorted.
	if (reg->nr_integers > 1)
		qsort(reg->integers, reg->nr_integers, sizeof(int), compare_int);
	if (reg->nr_strings > 1)
		qsort(reg->strings, reg->nr_strings, sizeof(char*), compare_string);
}

static bool PassRegister_SetFileName(int handle, struct string *filename)
{
	if (handle < 0)
		return false;
	if ((size_t)handle >= nr_registers) {
		registers = xrealloc_array(registers, nr_registers, handle+1, sizeof(struct passregister));
		nr_registers = handle+1;
	}
	read_register(handle, filename->text);
	return true;
}

static int *find_number(int handle, int n)
{
	struct passregister *reg = registers + handle;
	if (!reg->nr_integers)
		return NULL;
	return bsearch(&n, reg->integers, reg->nr_integers, sizeof(int), compare_int);
}

static bool PassRegister_RegistNumber(int handle, int n)
{
	if (handle < 0 || (size_t)handle >= nr_registers || !registers[handle].filename)
		return false;
	if (find_number(handle, n) != NULL) {
		if (registers[handle].dirty)
			maybe_write_register(handle);
		return true;
	}

	struct passregister *reg = registers + handle;
	reg->integers = xrealloc_array(reg->integers, reg->nr_integers, reg->nr_integers+1, sizeof(int));
	// NOTE: this could be improved by using O(n) insertion
	reg->integers[reg->nr_integers++] = n;
	qsort(reg->integers, reg->nr_integers, sizeof(int), compare_int);
	maybe_write_register(handle);
	return true;
}

static char **find_text(int handle, const char *text)
{
	struct passregister *reg = registers + handle;
	if (!reg->nr_strings)
		return NULL;
	char **exact = bsearch(&text, reg->strings, reg->nr_strings, sizeof(char*), compare_string);
	if (exact)
		return exact;
	for (size_t i = 0; i < reg->nr_strings; i++) {
		if (save_symbols_equal(reg->strings[i], text))
			return &reg->strings[i];
	}
	return NULL;
}

static bool PassRegister_RegistText(int handle, struct string *text)
{
	if (handle < 0 || (size_t)handle >= nr_registers || !registers[handle].filename)
		return false;
	if (find_text(handle, text->text) != NULL) {
		if (registers[handle].dirty)
			maybe_write_register(handle);
		return true;
	}

	struct passregister *reg = registers + handle;
	reg->strings = xrealloc_array(reg->strings, reg->nr_strings, reg->nr_strings+1, sizeof(char*));
	// NOTE: this could be improved by using O(n) insertion
	reg->strings[reg->nr_strings++] = strdup(text->text);
	qsort(reg->strings, reg->nr_strings, sizeof(char*), compare_string);
	maybe_write_register(handle);
	return true;
}

static bool PassRegister_UnregistNumber(int handle, int n)
{
	if (handle < 0 || (size_t)handle >= nr_registers || !registers[handle].filename)
		return false;

	struct passregister *reg = registers + handle;
	int *found = find_number(handle, n);
	if (found) {
		int i = found - reg->integers;
		reg->nr_integers--;
		memmove(found, found + 1, (reg->nr_integers - i) * sizeof(int));
		maybe_write_register(handle);
	}
	return true;
}

static bool PassRegister_UnregistText(int handle, struct string *text)
{
	if (handle < 0 || (size_t)handle >= nr_registers || !registers[handle].filename)
		return false;

	struct passregister *reg = registers + handle;
	char **found = find_text(handle, text->text);
	if (found) {
		int i = found - reg->strings;
		free(*found);
		reg->nr_strings--;
		memmove(found, found + 1, (reg->nr_strings - i) * sizeof(char*));
		maybe_write_register(handle);
	}
	return true;
}

static bool PassRegister_UnregistAll(int handle)
{
	if (handle < 0 || (size_t)handle >= nr_registers || !registers[handle].filename)
		return false;

	struct passregister *reg = registers + handle;
	if (!reg->nr_integers && !reg->nr_strings) {
		if (reg->dirty)
			maybe_write_register(handle);
		return true;
	}

	free_register_entries(reg);
	maybe_write_register(handle);
	return true;
}

static bool PassRegister_ExistNumber(int handle, int n)
{
	if (handle < 0 || (size_t)handle >= nr_registers || !registers[handle].filename)
		return false;
	return find_number(handle, n) != NULL;
}

static bool PassRegister_ExistText(int handle, struct string *text)
{
	if (handle < 0 || (size_t)handle >= nr_registers || !registers[handle].filename)
		return false;
	return find_text(handle, text->text) != NULL;
}

static void PassRegister_fini(void)
{
	passregister_batch_depth = 0;
	for (size_t i = 0; i < nr_registers; i++) {
		free(registers[i].filename);
		free_register_entries(&registers[i]);
	}
	free(registers);
	registers = NULL;
	nr_registers = 0;
}

HLL_LIBRARY(PassRegister,
	    HLL_EXPORT(SetFileName, PassRegister_SetFileName),
	    HLL_EXPORT(RegistNumber, PassRegister_RegistNumber),
	    HLL_EXPORT(RegistText, PassRegister_RegistText),
	    HLL_EXPORT(UnregistNumber, PassRegister_UnregistNumber),
	    HLL_EXPORT(UnregistText, PassRegister_UnregistText),
	    HLL_EXPORT(UnregistAll, PassRegister_UnregistAll),
	    HLL_EXPORT(ExistNumber, PassRegister_ExistNumber),
	    HLL_EXPORT(ExistText, PassRegister_ExistText),
	    HLL_EXPORT(_ModuleFini, PassRegister_fini));
