/* Copyright (C) 2022 kichikuou <KichikuouChrome@gmail.com>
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

#include <ctype.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "system4.h"
#include "system4/archive.h"
#include "system4/cg.h"
#include "system4/file.h"
#include "system4/hashtable.h"
#include "system4/mt19937int.h"
#include "system4/string.h"
#include "system4/little_endian.h"

#include "audio.h"
#include "hll.h"
#include "sact.h"
#include "xsystem4.h"
#include "ChrLoader.h"

/*
 * struct ChrHeader {
 *   char magic[4];  // "CHR\0"
 *   // the below are encrypted
 *   char type[4];  // "Mine" or "Enmy"
 * };  // Followed by a MineIndex or an EnmyIndex
 *
 * struct MineIndex {
 *   uint32_t info_offset;
 *   uint32_t cg_offset[4];
 *   uint32_t cg_size[4];
 *   uint32_t sound_offset;
 *   uint32_t sound_size;
 *   uint32_t string_offset[48];
 * };
 *
 * struct MineInfo {
 *   uint32_t id;
 *   uint32_t unknown[5];
 *   uint32_t status[24];
 *   char name[32];
 * };
 *
 * struct EnmyIndex {
 *   uint32_t info_offset;
 *   uint32_t cg_offset[3];
 *   uint32_t cg_size[3];
 *   uint32_t sound_offset;
 *   uint32_t sound_size;
 * };
 *
 * struct EnmyInfo {
 *   uint32_t id;
 *   uint32_t unknown[4];
 *   uint32_t status[17];
 *   char name[32];
 * };
 */

#define CHR_HEADER_READ_SIZE 512u
#define CHR_KEYSTREAM_MAX_CACHE (8u * 1024u * 1024u)

static char *chr_directory;
static struct hash_table *chr_table;      // Caches decrypted .chr headers / full files
static struct hash_table *chr_path_table; // Maps id -> resolved path from single dir scan
static bool chr_dir_indexed;
static struct mt19937 chr_mt;
static bool chr_mt_init;
static uint8_t *chr_keystream;
static size_t chr_keystream_len;
static size_t chr_keystream_cap;

struct chr_file {
	uint8_t *data;
	size_t size;
	bool full;
};

static void chr_file_free(void *value)
{
	struct chr_file *file = value;
	if (!file)
		return;
	free(file->data);
	free(file);
}

static bool is_enemy(const uint8_t *data)
{
	return !memcmp(data + 4, "Enmy", 4);
}

static void chr_xor_decrypt(uint8_t *buf, size_t len)
{
	if (!len)
		return;
	if (len > CHR_KEYSTREAM_MAX_CACHE) {
		mt19937_xorcode(buf, len, 12753);
		return;
	}
	if (!chr_mt_init) {
		mt19937_init(&chr_mt, 12753);
		chr_mt_init = true;
	}
	if (len > chr_keystream_cap) {
		size_t new_cap = chr_keystream_cap ? chr_keystream_cap : 1024u;
		while (new_cap < len) {
			if (new_cap >= CHR_KEYSTREAM_MAX_CACHE / 2u) {
				new_cap = CHR_KEYSTREAM_MAX_CACHE;
				break;
			}
			new_cap *= 2u;
		}
		chr_keystream = xrealloc(chr_keystream, new_cap);
		chr_keystream_cap = new_cap;
	}
	while (chr_keystream_len < len) {
		chr_keystream[chr_keystream_len++] = (uint8_t)mt19937_genrand(&chr_mt);
	}
	size_t i = 0;
	for (; i + 8 <= len; i += 8) {
		uint64_t a, b;
		memcpy(&a, buf + i, 8);
		memcpy(&b, chr_keystream + i, 8);
		a ^= b;
		memcpy(buf + i, &a, 8);
	}
	for (; i < len; i++) {
		buf[i] ^= chr_keystream[i];
	}
}

static bool chr_parse_filename_id(const char *name, int *id_out, bool *exact_ext_out)
{
	if (!name || !name[0])
		return false;
	const char *p = name;
	int val = 0;
	if (p[0] == '0') {
		p++;
	} else if (p[0] >= '1' && p[0] <= '9') {
		while (*p >= '0' && *p <= '9') {
			int d = *p - '0';
			if (val > (INT_MAX - d) / 10)
				return false;
			val = val * 10 + d;
			p++;
		}
	} else {
		return false;
	}
	if (p[0] != '.' ||
	    tolower((unsigned char)p[1]) != 'c' ||
	    tolower((unsigned char)p[2]) != 'h' ||
	    tolower((unsigned char)p[3]) != 'r' ||
	    p[4] != '\0')
		return false;
	*id_out = val;
	if (exact_ext_out)
		*exact_ext_out = (p[1] == 'c' && p[2] == 'h' && p[3] == 'r');
	return true;
}

static void chr_index_directory(const char *dir)
{
	char *dir_path = gamedir_path(dir);
	if (!dir_path)
		return;
	UDIR *d = opendir_utf8(dir_path);
	if (!d) {
		free(dir_path);
		return;
	}
	chr_path_table = ht_create(512);
	char *d_name;
	while ((d_name = readdir_utf8(d))) {
		int id = 0;
		bool exact_ext = false;
		if (chr_parse_filename_id(d_name, &id, &exact_ext)) {
			struct ht_slot *slot = ht_put_int(chr_path_table, id, NULL);
			if (!slot->value) {
				slot->value = path_join(dir_path, d_name);
			} else if (exact_ext) {
				const char *prev = slot->value;
				size_t prev_len = strlen(prev);
				if (prev_len < 4 || strcmp(prev + prev_len - 4, ".chr") != 0) {
					free(slot->value);
					slot->value = path_join(dir_path, d_name);
				}
			}
		}
		free(d_name);
	}
	closedir_utf8(d);
	free(dir_path);
	chr_dir_indexed = true;
}

static char *chr_resolve_path(int id, bool *must_free)
{
	if (chr_dir_indexed) {
		*must_free = false;
		if (id < 0 || !chr_path_table)
			return NULL;
		return ht_get_int(chr_path_table, id, NULL);
	}
	*must_free = true;
	size_t buf_len = strlen(chr_directory) + 32;
	char stack_buf[128];
	char *buf = buf_len <= sizeof(stack_buf) ? stack_buf : xmalloc(buf_len);
	snprintf(buf, buf_len, "%s/%d.chr", chr_directory, id);
	char *path = gamedir_path(buf);
	if (buf != stack_buf)
		free(buf);
	return path;
}

static struct chr_file *chr_get_header(int id)
{
	if (!chr_table || !chr_directory)
		return NULL;
	struct chr_file *existing = ht_get_int(chr_table, id, NULL);
	if (existing)
		return existing;

	bool must_free = false;
	char *path = chr_resolve_path(id, &must_free);
	if (!path)
		return NULL;

	struct chr_file *file = NULL;
	FILE *fp = file_open_utf8(path, "rb");
	if (fp) {
		uint8_t tmp[CHR_HEADER_READ_SIZE + 1];
		size_t total = 0;
		while (total < sizeof(tmp)) {
			size_t n = fread(tmp + total, 1, sizeof(tmp) - total, fp);
			if (n == 0)
				break;
			total += n;
		}
		bool read_err = ferror(fp) != 0;
		fclose(fp);
		if (!read_err) {
			if (total < 8 || memcmp(tmp, "CHR", 4)) {
				WARNING("%s: Wrong magic bytes", path);
			} else {
				bool full = (total <= CHR_HEADER_READ_SIZE);
				size_t size = full ? total : CHR_HEADER_READ_SIZE;
				uint8_t *data = xmalloc(size);
				memcpy(data, tmp, size);
				chr_xor_decrypt(data + 4, size - 4);
				file = xmalloc(sizeof(*file));
				file->data = data;
				file->size = size;
				file->full = full;
				ht_put_int(chr_table, id, NULL)->value = file;
			}
		}
	}
	if (must_free)
		free(path);
	return file;
}

static struct chr_file *chr_get(int id)
{
	if (!chr_table || !chr_directory)
		return NULL;
	struct chr_file *existing = ht_get_int(chr_table, id, NULL);
	if (existing && existing->full)
		return existing;

	bool must_free = false;
	char *path = chr_resolve_path(id, &must_free);
	if (!path)
		return NULL;

	size_t size = 0;
	uint8_t *data = file_read(path, &size);
	struct chr_file *file = NULL;
	if (!data) {
		// WARNING("Cannot load %s", path);
	} else if (size < 8 || memcmp(data, "CHR", 4)) {
		WARNING("%s: Wrong magic bytes", path);
		free(data);
	} else {
		chr_xor_decrypt(data + 4, size - 4);
		if (existing) {
			free(existing->data);
			existing->data = data;
			existing->size = size;
			existing->full = true;
			file = existing;
		} else {
			file = xmalloc(sizeof(*file));
			file->data = data;
			file->size = size;
			file->full = true;
			ht_put_int(chr_table, id, NULL)->value = file;
		}
	}
	if (must_free)
		free(path);
	return file;
}

static void ChrLoader_ModuleFini(void)
{
	free(chr_directory);
	chr_directory = NULL;
	if (chr_table) {
		ht_foreach_value(chr_table, chr_file_free);
		ht_free_int(chr_table);
		chr_table = NULL;
	}
	if (chr_path_table) {
		ht_foreach_value(chr_path_table, free);
		ht_free_int(chr_path_table);
		chr_path_table = NULL;
	}
	chr_dir_indexed = false;
	free(chr_keystream);
	chr_keystream = NULL;
	chr_keystream_len = 0;
	chr_keystream_cap = 0;
	chr_mt_init = false;
}

void chr_loader_init(const char *dir)
{
	ChrLoader_ModuleFini();
	chr_directory = strdup(dir);
	chr_table = ht_create(512);
	chr_index_directory(chr_directory);
}

bool chr_loader_exists(int id)
{
	if (!chr_table || !chr_directory)
		return false;
	if (ht_get_int(chr_table, id, NULL) != NULL)
		return true;
	if (chr_dir_indexed && (id < 0 || !chr_path_table || ht_get_int(chr_path_table, id, NULL) == NULL))
		return false;
	return chr_get_header(id) != NULL;
}

struct string *chr_loader_get_name(int id)
{
	struct chr_file *file = chr_get_header(id);
	if (!file || file->size < 12)
		return NULL;

	size_t offset = (size_t)LittleEndian_getDW(file->data, 8)
		+ (is_enemy(file->data) ? 88u : 120u);
	if (!file->full && (offset >= file->size || !memchr(file->data + offset, '\0', file->size - offset))) {
		file = chr_get(id);
		if (!file || file->size < 12)
			return NULL;
	}
	uint8_t *data = file->data;
	if (offset >= file->size)
		return NULL;
	size_t max_len = file->size - offset;
	size_t len = strnlen((char *)data + offset, max_len);
	return make_string((char *)data + offset, (unsigned int)len);
}

struct string *chr_loader_get_string(int id, int index)
{
	struct chr_file *file = chr_get(id);
	if (!file || is_enemy(file->data) || (unsigned)index >= 48)
		return NULL;
	size_t ofs_pos = 52 + (size_t)index * 4;
	if (ofs_pos + 4 > file->size)
		return NULL;

	uint32_t offset = LittleEndian_getDW(file->data, ofs_pos);
	if (!offset || offset >= file->size)
		return NULL;
	size_t max_len = file->size - offset;
	size_t len = strnlen((char *)file->data + offset, max_len);
	return make_string((char *)file->data + offset, (unsigned int)len);
}

int chr_loader_get_id(int id)
{
	struct chr_file *file = chr_get_header(id);
	if (!file || file->size < 12)
		return false;

	uint32_t offset = LittleEndian_getDW(file->data, 8);
	if (!file->full && (size_t)offset + 4 > file->size) {
		file = chr_get(id);
		if (!file || file->size < 12)
			return false;
	}
	if ((size_t)offset + 4 > file->size)
		return false;
	return LittleEndian_getDW(file->data, offset);
}

int chr_loader_get_status(int id, int type)
{
	struct chr_file *file = chr_get_header(id);
	if (!file || file->size < 12)
		return false;

	const int mine_indices[26] = {
		 6,  7,  8,  9, 10, 11, 12, 13, 14, 15, 16, 17, 18,
		19, 20, 23, 24, 21, 22, -1, -1, 25, 26, 27, 28, 29
	};
	const int enmy_indices[26] = {
		 5,  6,  7,  8,  9, 10, 11, 12, 13, 14, 15, 16, -1,
		-1, -1, -1, -1, -1, -1, -1, -1, 17, 18, 19, 20, 21
	};
	int index = (unsigned)type >= 26 ? -1
		: is_enemy(file->data) ? enmy_indices[type] : mine_indices[type];
	if (index < 0) {
		WARNING("nType Error nType==%d", type);
		return false;
	}

	size_t offset = (size_t)LittleEndian_getDW(file->data, 8) + (size_t)index * 4;
	if (!file->full && offset + 4 > file->size) {
		file = chr_get(id);
		if (!file || file->size < 12)
			return false;
	}
	if (offset + 4 > file->size)
		return false;
	return LittleEndian_getDW(file->data, offset);
}

int chr_loader_get_blob_handle(int id, int index)
{
	struct chr_file *file = chr_get_header(id);
	if (index < 0 || index > 4 || !file)
		return 0;
	if (index == 3 && is_enemy(file->data))
		return 0;
	return (id << 3) + index + 1;
}

void *chr_loader_get_blob(int blob_handle, size_t *size)
{
	if (size)
		*size = 0;
	if (!blob_handle)
		return NULL;
	int id = blob_handle >> 3;
	int index = (blob_handle & 7) - 1;
	struct chr_file *file = chr_get(id);
	if (!file || index < 0 || index > 4)
		return NULL;
	uint8_t *data = file->data;

	size_t ofs_ofs;
	size_t size_ofs;
	if (is_enemy(data)) {
		if (index == 4) {
			ofs_ofs = 36;
			size_ofs = 40;
		} else if (index == 3) {
			return NULL;
		} else {
			ofs_ofs = 12 + index * 4;
			size_ofs = 24 + index * 4;
		}
	} else {
		if (index == 4) {
			ofs_ofs = 44;
			size_ofs = 48;
		} else {
			ofs_ofs = 12 + index * 4;
			size_ofs = 28 + index * 4;
		}
	}
	if (ofs_ofs + 4 > file->size || size_ofs + 4 > file->size)
		return NULL;
	size_t offset = LittleEndian_getDW(data, ofs_ofs);
	size_t blob_size = LittleEndian_getDW(data, size_ofs);
	if (offset > file->size || blob_size > file->size - offset)
		return NULL;
	if (size)
		*size = blob_size;
	return data + offset;
}

static void chr_archive_free_data(struct archive_data *data)
{
	if (!data)
		return;
	free(data->data);
	free(data);
}

static struct archive_ops chr_archive_ops = {
	.free_data = chr_archive_free_data
};

static struct archive chr_archive = { .mmapped = false, .ops = &chr_archive_ops };

struct archive_data *chr_loader_get_blob_as_archive_data(int blob_handle)
{
	size_t size;
	uint8_t *data = chr_loader_get_blob(blob_handle, &size);
	if (!data)
		return NULL;

	// Copy the blob so audio channels own their buffer independently of
	// ChrLoader's cached .chr table across chr_loader_init / ModuleFini.
	uint8_t *copy = xmalloc(size);
	if (size > 0)
		memcpy(copy, data, size);

	struct archive_data *dfile = xcalloc(1, sizeof(struct archive_data));
	dfile->size = size;
	dfile->data = copy;
	dfile->archive = &chr_archive;
	return dfile;
}

static bool ChrLoader_Init(void)
{
	chr_loader_init("CHR");
	return true;
}

static bool ChrLoader_LoadCG(int sprite, int x, int y, int id, int type)
{
	struct sact_sprite *sp = sact_get_sprite(sprite);
	if (!sp)
		return false;

	struct chr_file *file = chr_get(id);
	if (!file)
		return false;
	uint8_t *data = file->data;

	int index = -1;
	switch (type) {
	case 0: // Unit
		index = is_enemy(data) ? 0 : 1;
		break;
	case 1: // Attack
		index = is_enemy(data) ? 1 : 2;
		break;
	case 2: // Damage
		index = is_enemy(data) ? 2 : 3;
		break;
	case 3: // Face
		index = is_enemy(data) ? -1 : 0;
		break;
	}
	if (index < 0)
		return false;

	size_t size;
	uint8_t *blob = chr_loader_get_blob(chr_loader_get_blob_handle(id, index), &size);
	if (!blob)
		return false;

	struct cg *cg = cg_load_buffer(blob, size);
	if (!cg)
		return false;
	sprite_set_cg(sp, cg);
	cg_free(cg);
	return true;
}

static bool ChrLoader_LoadWavFile(int sound_channel, int id)
{
	int blob = chr_loader_get_blob_handle(id, 4);
	struct archive_data *dfile = chr_loader_get_blob_as_archive_data(blob);
	if (!dfile || !wav_prepare_from_archive_data(sound_channel, AUDIO_NO_METADATA, dfile)) {
		WARNING("ChrLoader.LoadWavFile %d failed", id);
		return false;
	}
	return true;
}

static bool ChrLoader_LoadSentence(int id, int type, struct string **msg)
{
	if (!msg)
		return false;
	struct string *s = chr_loader_get_string(id, type);
	if (!s)
		return false;
	if (*msg)
		free_string(*msg);
	*msg = s;
	return true;
}

static bool ChrLoader_GetName(int id, struct string **name)
{
	if (!name)
		return false;
	struct string *s = chr_loader_get_name(id);
	if (!s)
		return false;
	if (*name)
		free_string(*name);
	*name = s;
	return true;
}

HLL_LIBRARY(ChrLoader,
	    HLL_EXPORT(_ModuleFini, ChrLoader_ModuleFini),
	    HLL_EXPORT(Init, ChrLoader_Init),
	    HLL_EXPORT(LoadCG, ChrLoader_LoadCG),
	    HLL_EXPORT(LoadWavFile, ChrLoader_LoadWavFile),
	    HLL_EXPORT(LoadSentence, ChrLoader_LoadSentence),
	    HLL_EXPORT(GetName, ChrLoader_GetName),
	    HLL_EXPORT(GetStatus, chr_loader_get_status),
	    HLL_EXPORT(IsExist, chr_loader_exists)
	    );
