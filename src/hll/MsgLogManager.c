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

#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include "system4.h"
#include "system4/file.h"
#include "system4/little_endian.h"
#include "system4/string.h"
#include "savedata.h"
#include "xsystem4.h"
#include "hll.h"
#include "MsgLogManager.h"

static size_t msg_log_size = 0;
static size_t msg_log_i = 0;
static int msg_log_line_max = 0;
struct msg_log_entry *msg_log = NULL;

#define LOG_MAX 2048

static void msg_log_clear(void)
{
	for (size_t i = 0; i < msg_log_i; i++) {
		if (msg_log[i].data_type == MSG_LOG_STRING && msg_log[i].s)
			free_string(msg_log[i].s);
	}
	msg_log_i = 0;
}

static void msg_log_alloc(void)
{
	if (msg_log_i < msg_log_size)
		return;
	if (!msg_log_size)
		msg_log_size = 1;

	// rotate log
	if (msg_log_i >= LOG_MAX) {
		for (size_t i = 0; i < msg_log_i - LOG_MAX/2; i++) {
			if (msg_log[i].data_type == MSG_LOG_STRING)
				free_string(msg_log[i].s);
		}
		memcpy(msg_log, msg_log + (msg_log_i - LOG_MAX/2), sizeof(struct msg_log_entry) * LOG_MAX/2);
		msg_log_i = LOG_MAX/2;
		return;
	}

	msg_log = xrealloc(msg_log, sizeof(struct msg_log_entry) * msg_log_size * 2);
	msg_log_size *= 2;
}

int MsgLogManager_Numof(void)
{
	return msg_log_i;
}

static void MsgLogManager_AddInt(int type, int value)
{
	msg_log_alloc();
	msg_log[msg_log_i++] = (struct msg_log_entry) {
		.data_type = MSG_LOG_INT,
		.type = type,
		.i = value
	};
}

static void MsgLogManager_AddString(int type, struct string *str)
{
	msg_log_alloc();
	msg_log[msg_log_i++] = (struct msg_log_entry) {
		.data_type = MSG_LOG_STRING,
		.type = type,
		.s = string_ref(str ? str : &EMPTY_STRING)
	};
}

static int MsgLogManager_GetType(int index)
{
	if (index < 0 || (size_t)index >= msg_log_i)
		return 0;
	return msg_log[index].type;
}

static int MsgLogManager_GetInt(int index)
{
	if (index < 0 || (size_t)index >= msg_log_i)
		return 0;
	if (msg_log[index].data_type == MSG_LOG_INT)
		return msg_log[index].i;
	if (msg_log[index].s) {
		if (msg_log[index].s->size >= 4)
			return (int)LittleEndian_getDW((const uint8_t *)msg_log[index].s->text, 0);
		if (msg_log[index].s->size == 3) {
			/* 4-byte on-disk blob whose 4th byte was 0 (NUL) was loaded as 3-byte string */
			uint8_t b[4] = {
				(uint8_t)msg_log[index].s->text[0],
				(uint8_t)msg_log[index].s->text[1],
				(uint8_t)msg_log[index].s->text[2],
				0
			};
			return (int)LittleEndian_getDW(b, 0);
		}
	}
	return 0;
}

static void MsgLogManager_GetString(int index, struct string **str)
{
	if (!str)
		return;
	if (*str)
		free_string(*str);
	if (index >= 0 && (size_t)index < msg_log_i && msg_log[index].data_type == MSG_LOG_STRING && msg_log[index].s)
		*str = string_ref(msg_log[index].s);
	else
		*str = string_ref(&EMPTY_STRING);
}

static int MsgLogManager_Save(struct string *filename)
{
	if (!filename || !filename->size)
		return 0;
	char *path = savedir_path(filename->text);
	char *tmp_path = NULL;
	FILE *f = atomic_save_open(path, "wb", &tmp_path);
	if (!f) {
		WARNING("MsgLogManager.Save: fopen('%s'): %s", display_utf0(path), strerror(errno));
		free(path);
		return 0;
	}
	uint8_t hdr[8];
	LittleEndian_putDW(hdr, 0, (uint32_t)msg_log_i);
	bool ok = fwrite(hdr, 4, 1, f) == 1;
	for (size_t i = 0; ok && i < msg_log_i; i++) {
		struct msg_log_entry *e = &msg_log[i];
		LittleEndian_putDW(hdr, 0, (uint32_t)e->type);
		if (e->data_type == MSG_LOG_INT) {
			uint8_t val[4];
			LittleEndian_putDW(hdr, 4, 4);
			LittleEndian_putDW(val, 0, (uint32_t)e->i);
			ok = fwrite(hdr, 8, 1, f) == 1 && fwrite(val, 4, 1, f) == 1;
		} else {
			const char *s = e->s ? e->s->text : "";
			size_t slen = e->s ? (size_t)e->s->size + 1 : 1;
			LittleEndian_putDW(hdr, 4, (uint32_t)slen);
			ok = fwrite(hdr, 8, 1, f) == 1 && fwrite(s, slen, 1, f) == 1;
		}
	}
	if (!ok) {
		atomic_save_abort(f, tmp_path);
		free(path);
		return 0;
	}
	bool committed = atomic_save_commit(f, path, tmp_path, false);
	free(path);
	return committed ? 1 : 0;
}

static int MsgLogManager_Load(struct string *filename)
{
	if (!filename || !filename->size)
		return 0;
	char *path = savedir_path(filename->text);
	size_t data_size = 0;
	uint8_t *data = file_read(path, &data_size);
	free(path);
	if (!data)
		return 0;
	if (data_size < 4) {
		free(data);
		return 0;
	}
	uint32_t count = LittleEndian_getDW(data, 0);
	if (count > 100000) {
		free(data);
		return 0;
	}
	/* Pass 1: validate entire file before mutating live log */
	size_t pos = 4;
	for (uint32_t i = 0; i < count; i++) {
		if (data_size - pos < 8) {
			free(data);
			return 0;
		}
		uint32_t blen = LittleEndian_getDW(data, pos + 4);
		pos += 8;
		if (blen > data_size - pos) {
			free(data);
			return 0;
		}
		pos += blen;
	}
	if (pos != data_size) {
		free(data);
		return 0;
	}

	/* Pass 2: apply validated log */
	msg_log_clear();
	pos = 4;
	for (uint32_t i = 0; i < count; i++) {
		int32_t type = (int32_t)LittleEndian_getDW(data, pos);
		uint32_t blen = LittleEndian_getDW(data, pos + 4);
		pos += 8;
		const uint8_t *payload = data + pos;
		pos += blen;
		if (blen == 4 && (type >= 1000 || payload[3] != 0 || memchr(payload, 0, 3) != NULL)) {
			MsgLogManager_AddInt(type, (int32_t)LittleEndian_getDW(payload, 0));
		} else {
			size_t slen = (blen > 0 && payload[blen - 1] == 0) ? blen - 1 : blen;
			struct string *s = make_string((const char *)payload, slen);
			MsgLogManager_AddString(type, s);
			free_string(s);
		}
	}
	free(data);
	return 1;
}

static void MsgLogManager_SetLineMax(int line_max)
{
	msg_log_line_max = line_max;
}

HLL_WARN_UNIMPLEMENTED(0, int,  MsgLogManager, GetInterface, void);

static void MsgLogManager_ModuleFini(void)
{
	msg_log_clear();
	free(msg_log);
	msg_log = NULL;
	msg_log_size = 0;
	msg_log_i = 0;
	msg_log_line_max = 0;
}

HLL_LIBRARY(MsgLogManager,
	    HLL_EXPORT(_ModuleFini, MsgLogManager_ModuleFini),
	    HLL_EXPORT(Numof, MsgLogManager_Numof),
	    HLL_EXPORT(AddInt, MsgLogManager_AddInt),
	    HLL_EXPORT(AddString, MsgLogManager_AddString),
	    HLL_EXPORT(GetType, MsgLogManager_GetType),
	    HLL_EXPORT(GetInt, MsgLogManager_GetInt),
	    HLL_EXPORT(GetString, MsgLogManager_GetString),
	    HLL_EXPORT(Save, MsgLogManager_Save),
	    HLL_EXPORT(Load, MsgLogManager_Load),
	    HLL_EXPORT(SetLineMax, MsgLogManager_SetLineMax),
	    HLL_EXPORT(GetInterface, MsgLogManager_GetInterface));
