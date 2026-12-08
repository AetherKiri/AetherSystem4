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
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "system4/little_endian.h"
#include "system4/string.h"
#include "system4/utfsjis.h"

#include "vm/page.h"
#include "xsystem4.h"

#include "AnteaterADVEngine.h"
#include "iarray.h"
#include "hll.h"

/*
 * AnteaterADVEngine
 * -----------------
 * This library was first introduced in Shaman's Sanctuary, however the
 * functions existed as part of StoatSpriteEngine before that.
 */

struct adv_log {
	unsigned nr_lines;
	struct string **lines;
	unsigned nr_voices;
	int *voices;
	struct string **voice_names;
};

static bool enabled = true;
static bool adv_string_voices = false;
static bool adv_has_window = false;
static int current_window = 0;

// A circular buffer of logs.
#define LOG_BUFFER_SIZE 1000
static struct adv_log *logs = NULL;
static unsigned log_first;
static unsigned log_last;

static void AnteaterADVEngine_PreLink(void);

static void init_log(struct adv_log *log)
{
	log->lines = malloc(sizeof(struct string*));
	log->lines[0] = make_string("", 0);
	log->nr_lines = 1;
}

static void free_log(struct adv_log *log)
{
	for (unsigned i = 0; i < log->nr_lines; i++) {
		free_string(log->lines[i]);
	}
	if (log->voice_names) {
		for (unsigned i = 0; i < log->nr_voices; i++) {
			if (log->voice_names[i])
				free_string(log->voice_names[i]);
		}
		free(log->voice_names);
	}
	free(log->lines);
	free(log->voices);
	log->nr_lines = 0;
	log->lines = NULL;
	log->nr_voices = 0;
	log->voices = NULL;
	log->voice_names = NULL;
}

// Ensure there is at least one log allocated
static void ensure_log(void)
{
	if (!logs) {
		logs = xcalloc(LOG_BUFFER_SIZE, sizeof(struct adv_log));
		init_log(&logs[0]);
		log_first = log_last = 0;
	}
}

static struct adv_log *current_log()
{
	ensure_log();
	return &logs[log_last];
}

static struct string **current_line(struct adv_log *log)
{
	assert(log->nr_lines);
	return &log->lines[log->nr_lines-1];
}

void ADVLogList_Clear(void)
{
	// XXX: this function works even if logging is disabled
	if (!logs) return;
	for (unsigned i = log_first;; i = (i + 1) % LOG_BUFFER_SIZE) {
		free_log(&logs[i]);
		if (i == log_last)
			break;
	}
	free(logs);
	logs = NULL;
	current_window = 0;
}

void ADVLogList_AddText(struct string **text)
{
	if (!enabled) return;
	struct string **line = current_line(current_log());
	string_append(line, *text);
}

void ADVLogList_AddNewLine(void)
{
	if (!enabled) return;
	struct adv_log *log = current_log();
	log->lines = xrealloc_array(log->lines, log->nr_lines, log->nr_lines+1, sizeof(struct string*));
	log->lines[log->nr_lines++] = make_string("", 0);
}

static void advlog_push_new_page(void)
{
	ensure_log();
	log_last = (log_last + 1) % LOG_BUFFER_SIZE;
	if (log_last == log_first) {
		free_log(&logs[log_first]);
		log_first = (log_first + 1) % LOG_BUFFER_SIZE;
	}
	init_log(&logs[log_last]);
}

void ADVLogList_AddNewPage(void)
{
	if (!enabled) return;
	advlog_push_new_page();
}

void ADVLogList_AddVoice(int voice_no)
{
	if (!enabled) return;
	struct adv_log *log = current_log();
	log->voices = xrealloc_array(log->voices, log->nr_voices, log->nr_voices+1, sizeof(int));
	log->voices[log->nr_voices++] = voice_no;
}

static void ADVLogList_AddVoice_str(struct string *voice_name)
{
	if (!enabled) return;
	struct adv_log *log = current_log();
	log->voice_names = xrealloc_array(log->voice_names, log->nr_voices, log->nr_voices+1, sizeof(struct string*));
	log->voice_names[log->nr_voices++] = voice_name ? string_dup(voice_name) : string_ref(&EMPTY_STRING);
}

void ADVLogList_SetEnable(bool on)
{
	enabled = on;
}

bool ADVLogList_IsEnable(void)
{
	return enabled;
}

int ADVLogList_GetNumofADVLog(void)
{
	if (!logs) return 1;
	return (log_last - log_first + LOG_BUFFER_SIZE) % LOG_BUFFER_SIZE + 1;
}

static struct adv_log *log_entry(int log_no)
{
	// NOTE: AnteaterADVEngine.dll segfaults on invalid index
	ensure_log();
	if (log_no < 0 || (unsigned)log_no >= ADVLogList_GetNumofADVLog())
		VM_ERROR("Invalid log number: %d", log_no);
	return &logs[(log_first + log_no) % LOG_BUFFER_SIZE];
}

int ADVLogList_GetNumofADVLogText(int log_no)
{
	return log_entry(log_no)->nr_lines;
}

static struct string *ADVLogList_GetADVLogText_value(int log_no, int line_no)
{
	struct adv_log *log = log_entry(log_no);
	// NOTE: AnteaterADVEngine.dll segfaults on invalid index
	if (line_no < 0 || (unsigned)line_no >= log->nr_lines)
		VM_ERROR("Invalid line number: %d", line_no);

	return cjk_display_log_line(log->lines[line_no]);
}

void ADVLogList_GetADVLogText(int log_no, int line_no, struct string **text)
{
	struct string *line = ADVLogList_GetADVLogText_value(log_no, line_no);
	if (*text)
		free_string(*text);
	*text = line;
}

int ADVLogList_GetNumofADVLogVoice(int log_no)
{
	return log_entry(log_no)->nr_voices;
}

int ADVLogList_GetADVLogVoice(int log_no, int voice_no)
{
	struct adv_log *log = log_entry(log_no);
	if (voice_no < 0 || (unsigned)voice_no >= log->nr_voices || !log->voices)
		VM_ERROR("Invalid voice number: %d", voice_no);

	return log->voices[voice_no];
}

static struct string *ADVLogList_GetADVLogVoice_value(int log_no, int voice_no)
{
	struct adv_log *log = log_entry(log_no);
	if (voice_no < 0 || (unsigned)voice_no >= log->nr_voices || !log->voice_names)
		return string_ref(&EMPTY_STRING);
	return string_ref(log->voice_names[voice_no]);
}

static void ADVLogList_GetADVLogVoice_str(int log_no, int voice_no, struct string **voice_out)
{
	if (!voice_out)
		return;
	struct string *name = ADVLogList_GetADVLogVoice_value(log_no, voice_no);
	if (*voice_out)
		free_string(*voice_out);
	*voice_out = name;
}

int ADVLogList_GetADVLogVoiceLast(int log_no)
{
	struct adv_log *log = log_entry(log_no);
	unsigned nr_voices = log->nr_voices;
	if (!nr_voices || !log->voices)
		return 0;
	return log->voices[nr_voices - 1];
}

struct adl_bin_writer {
	uint8_t *data;
	size_t size;
	size_t cap;
};

static void adl_bin_reserve(struct adl_bin_writer *w, size_t extra)
{
	if (w->size + extra <= w->cap)
		return;
	size_t ncap = w->cap ? w->cap * 2 : 1024;
	while (ncap < w->size + extra)
		ncap *= 2;
	w->data = xrealloc(w->data, ncap);
	w->cap = ncap;
}

static void adl_bin_write_u8(struct adl_bin_writer *w, uint8_t v)
{
	adl_bin_reserve(w, 1);
	w->data[w->size++] = v;
}

static void adl_bin_write_i32(struct adl_bin_writer *w, int32_t v)
{
	adl_bin_reserve(w, 4);
	LittleEndian_putDW(w->data, w->size, (uint32_t)v);
	w->size += 4;
}

static void adl_bin_write_cstr(struct adl_bin_writer *w, const struct string *s)
{
	const char *txt = s ? s->text : "";
	size_t len = s ? strlen(s->text) : 0;
	adl_bin_reserve(w, len + 1);
	if (len > 0)
		memcpy(w->data + w->size, txt, len);
	w->data[w->size + len] = 0;
	w->size += len + 1;
}

static void advlog_write_unpacked_string(struct iarray_writer *w, const struct string *s)
{
	if (s) {
		for (size_t i = 0; i < (size_t)s->size && s->text[i] != '\0'; i++)
			iarray_write(w, (int32_t)(int8_t)s->text[i]);
	}
	iarray_write(w, 0);
}

static bool advlog_save_native_packed(struct page **iarray)
{
	struct adl_bin_writer w = {0};
	adl_bin_write_u8(&w, 'A');
	adl_bin_write_u8(&w, 'D');
	adl_bin_write_u8(&w, 'L');
	adl_bin_write_u8(&w, 0);
	adl_bin_write_i32(&w, 1); /* native PC v1 (string voices) */

	int nr_logs = ADVLogList_GetNumofADVLog();
	adl_bin_write_i32(&w, nr_logs);
	for (unsigned i = 0; i < (unsigned)nr_logs; i++) {
		struct adv_log *log = &logs[(log_first + i) % LOG_BUFFER_SIZE];
		adl_bin_write_i32(&w, (int32_t)log->nr_lines);
		for (unsigned j = 0; j < log->nr_lines; j++)
			adl_bin_write_cstr(&w, log->lines[j]);
		adl_bin_write_i32(&w, (int32_t)log->nr_voices);
		for (unsigned j = 0; j < log->nr_voices; j++) {
			const struct string *vs = (log->voice_names && log->voice_names[j])
				? log->voice_names[j] : &EMPTY_STRING;
			adl_bin_write_cstr(&w, vs);
		}
	}
	adl_bin_write_u8(&w, enabled ? 1 : 0);
	adl_bin_write_i32(&w, current_window);
	while (w.size & 3)
		adl_bin_write_u8(&w, 0);

	int nr_words = (int)(w.size / 4);
	union vm_value dim = { .i = nr_words };
	struct page *page = alloc_array(1, &dim, AIN_ARRAY_INT, 0, false);
	for (int i = 0; i < nr_words; i++)
		page->values[i].i = (int32_t)LittleEndian_getDW(w.data, (size_t)i * 4);
	free(w.data);

	if (*iarray) {
		delete_page_vars(*iarray);
		free_page(*iarray);
	}
	*iarray = page;
	return true;
}

bool ADVLogList_Save(struct page **iarray)
{
	ensure_log();

	/* Native PC AnteaterADVEngine (Evenicle / Rance 03) uses packed binary "ADL\0" v1 */
	if (adv_string_voices)
		return advlog_save_native_packed(iarray);

	/* Native PC AnteaterADVEngine (Rance Quest / Rance 01 / Rance 09) uses unpacked
	 * "ADL\0" v0 with 1 sign-extended byte per int32 (+ trailing m_nCurrentWindow
	 * when AddText takes a window_no argument). */
	struct iarray_writer b;
	iarray_init_writer(&b, "ADL");
	iarray_write(&b, 0);
	int nr_logs = ADVLogList_GetNumofADVLog();
	iarray_write(&b, nr_logs);
	for (unsigned i = 0; i < (unsigned)nr_logs; i++) {
		struct adv_log *log = &logs[(log_first + i) % LOG_BUFFER_SIZE];
		iarray_write(&b, log->nr_lines);
		for (unsigned j = 0; j < log->nr_lines; j++) {
			advlog_write_unpacked_string(&b, log->lines[j]);
		}
		iarray_write(&b, log->nr_voices);
		for (unsigned j = 0; j < log->nr_voices; j++) {
			iarray_write(&b, log->voices ? log->voices[j] : 0);
		}
	}
	iarray_write(&b, enabled ? 1 : 0);
	if (adv_has_window)
		iarray_write(&b, current_window);

	// write integers into caller array variable
	if (*iarray) {
		delete_page_vars(*iarray);
		free_page(*iarray);
	}
	*iarray = iarray_to_page(&b);
	iarray_free_writer(&b);
	return true;
}

struct adl_bin_reader {
	const uint8_t *data;
	size_t size;
	size_t pos;
	bool error;
};

static uint8_t adl_bin_read_u8(struct adl_bin_reader *r)
{
	if (r->error || r->pos >= r->size) {
		r->error = true;
		return 0;
	}
	return r->data[r->pos++];
}

static int32_t adl_bin_read_i32(struct adl_bin_reader *r)
{
	if (r->error || r->size - r->pos < 4) {
		r->error = true;
		return 0;
	}
	int32_t v = (int32_t)LittleEndian_getDW(r->data, r->pos);
	r->pos += 4;
	return v;
}

static struct string *adl_bin_read_cstr(struct adl_bin_reader *r, bool alloc)
{
	if (r->error || r->pos >= r->size) {
		r->error = true;
		return NULL;
	}
	const uint8_t *start = r->data + r->pos;
	const uint8_t *end = memchr(start, 0, r->size - r->pos);
	if (!end) {
		r->error = true;
		return NULL;
	}
	size_t len = (size_t)(end - start);
	r->pos += len + 1;
	if (!alloc)
		return NULL;
	return make_string((const char *)start, len);
}

static bool adl_bin_skip_entry(struct adl_bin_reader *r, int version)
{
	int32_t nr_lines = adl_bin_read_i32(r);
	if (r->error || nr_lines < 0 || nr_lines > 10000) {
		r->error = true;
		return false;
	}
	for (int32_t j = 0; j < nr_lines; j++) {
		adl_bin_read_cstr(r, false);
		if (r->error)
			return false;
	}
	int32_t nr_voices = adl_bin_read_i32(r);
	if (r->error || nr_voices < 0 || nr_voices > 10000) {
		r->error = true;
		return false;
	}
	if (version == 1) {
		for (int32_t j = 0; j < nr_voices; j++) {
			adl_bin_read_cstr(r, false);
			if (r->error)
				return false;
		}
	} else {
		if ((size_t)nr_voices > (r->size - r->pos) / 4) {
			r->error = true;
			return false;
		}
		r->pos += (size_t)nr_voices * 4;
	}
	return true;
}

/* Native PC AnteaterADVEngine.dll / Rance03.exe packed binary "ADL\0" format:
 *   4B "ADL\0", i32 version (0=int voices, 1=cstr voices), i32 count,
 *   count * (i32 nr_lines, cstr[nr_lines], i32 nr_voices, voice[nr_voices]),
 *   u8 enabled, [i32 extra (required in v1, optional in v0)], 0..3 pad bytes.
 */
static bool load_native_adv_log(struct page *data)
{
	if (!data || data->type != ARRAY_PAGE || data->array.rank != 1)
		return false;
	if (data->a_type != AIN_ARRAY_INT
			&& (data->a_type != AIN_ARRAY || data->array.element_type.data != AIN_INT))
		return false;
	if (data->nr_vars < 4 || data->nr_vars > INT_MAX / 4)
		return false;
	if ((uint32_t)data->values[0].i != 0x004c4441u) /* "ADL\0" */
		return false;

	size_t raw_size = (size_t)data->nr_vars * 4;
	uint8_t *raw = malloc(raw_size);
	if (!raw)
		return false;
	for (int i = 0; i < data->nr_vars; i++)
		LittleEndian_putDW(raw, (size_t)i * 4, (uint32_t)data->values[i].i);

	/* Pass 1: validate entire stream before mutating live log state */
	struct adl_bin_reader r = { .data = raw, .size = raw_size, .pos = 4, .error = false };
	int32_t version = adl_bin_read_i32(&r);
	int32_t nr_pages = adl_bin_read_i32(&r);
	if (r.error || (version != 0 && version != 1) || nr_pages < 0 || nr_pages > 10000) {
		free(raw);
		return false;
	}
	for (int32_t i = 0; i < nr_pages; i++) {
		if (!adl_bin_skip_entry(&r, version)) {
			free(raw);
			return false;
		}
	}
	uint8_t enabled_byte = adl_bin_read_u8(&r);
	if (r.error || enabled_byte > 1) {
		free(raw);
		return false;
	}
	int32_t loaded_window = 0;
	if (version == 1) {
		loaded_window = adl_bin_read_i32(&r);
		if (r.error || r.size - r.pos >= 4) {
			free(raw);
			return false;
		}
	} else {
		size_t rem = r.size - r.pos;
		if (rem >= 8) {
			free(raw);
			return false;
		}
		if (rem >= 4)
			loaded_window = adl_bin_read_i32(&r);
	}

	/* Pass 2: populate log circular buffer (keeping up to LOG_BUFFER_SIZE most recent) */
	ADVLogList_Clear();
	enabled = (enabled_byte == 1);
	current_window = loaded_window;

	if (nr_pages == 0) {
		ensure_log();
		free(raw);
		return true;
	}

	struct adl_bin_reader r2 = { .data = raw, .size = raw_size, .pos = 12, .error = false };
	int32_t skip = nr_pages > LOG_BUFFER_SIZE ? nr_pages - LOG_BUFFER_SIZE : 0;
	for (int32_t i = 0; i < skip; i++)
		adl_bin_skip_entry(&r2, version);

	int32_t keep = nr_pages - skip;
	logs = xcalloc(LOG_BUFFER_SIZE, sizeof(struct adv_log));
	log_first = 0;
	log_last = (unsigned)(keep - 1);

	for (int32_t i = 0; i < keep; i++) {
		struct adv_log *log = &logs[i];
		int32_t nr_lines = adl_bin_read_i32(&r2);
		if (nr_lines == 0) {
			init_log(log);
		} else {
			log->lines = xcalloc((size_t)nr_lines, sizeof(struct string*));
			for (int32_t j = 0; j < nr_lines; j++)
				log->lines[j] = adl_bin_read_cstr(&r2, true);
			log->nr_lines = (unsigned)nr_lines;
		}

		int32_t nr_voices = adl_bin_read_i32(&r2);
		if (nr_voices > 0) {
			if (version == 1) {
				if (adv_string_voices) {
					log->voice_names = xcalloc((size_t)nr_voices, sizeof(struct string*));
					for (int32_t j = 0; j < nr_voices; j++)
						log->voice_names[j] = adl_bin_read_cstr(&r2, true);
				} else {
					log->voices = xcalloc((size_t)nr_voices, sizeof(int));
					for (int32_t j = 0; j < nr_voices; j++) {
						struct string *vs = adl_bin_read_cstr(&r2, true);
						log->voices[j] = vs ? atoi(vs->text) : 0;
						if (vs)
							free_string(vs);
					}
				}
			} else {
				if (adv_string_voices) {
					log->voice_names = xcalloc((size_t)nr_voices, sizeof(struct string*));
					for (int32_t j = 0; j < nr_voices; j++) {
						int32_t vno = adl_bin_read_i32(&r2);
						char buf[32];
						int n = vno ? snprintf(buf, sizeof(buf), "%d", vno) : 0;
						log->voice_names[j] = make_string(buf, n > 0 ? (size_t)n : 0);
					}
				} else {
					log->voices = xcalloc((size_t)nr_voices, sizeof(int));
					for (int32_t j = 0; j < nr_voices; j++)
						log->voices[j] = adl_bin_read_i32(&r2);
				}
			}
			log->nr_voices = (unsigned)nr_voices;
		}
	}

	free(raw);
	return true;
}

static bool advlog_skip_unpacked_string(struct iarray_reader *r)
{
	while (iarray_read(r) != 0) {
		if (r->error)
			return false;
	}
	return !r->error;
}

static bool advlog_validate_unpacked(struct page *data, int version, bool single_voice,
		int *nr_pages_out, bool *enabled_out, int *window_out)
{
	struct iarray_reader r;
	if (!iarray_init_reader(&r, data, "ADL"))
		return false;
	if (iarray_read(&r) != version || r.error)
		return false;
	int nr_pages = iarray_read(&r);
	if (r.error || nr_pages < 0 || nr_pages > 10000)
		return false;
	for (int i = 0; i < nr_pages; i++) {
		int nr_lines = iarray_read(&r);
		if (r.error || nr_lines < 0 || nr_lines > 10000)
			return false;
		for (int j = 0; j < nr_lines; j++) {
			if (!advlog_skip_unpacked_string(&r))
				return false;
		}
		if (single_voice) {
			/* Rance 02 StoatSpriteEngine: single i32 voice_no per entry */
			(void)iarray_read(&r);
			if (r.error)
				return false;
		} else {
			int nr_voices = iarray_read(&r);
			if (r.error || nr_voices < 0 || nr_voices > 10000)
				return false;
			if (version == 2) {
				for (int j = 0; j < nr_voices; j++) {
					if (!advlog_skip_unpacked_string(&r))
						return false;
				}
			} else {
				for (int j = 0; j < nr_voices; j++) {
					(void)iarray_read(&r);
					if (r.error)
						return false;
				}
			}
		}
	}
	int en = iarray_read(&r);
	if (r.error || (en != 0 && en != 1))
		return false;
	/* Rance 01 / Rance 09 append an extra i32 m_nCurrentWindow after enabled */
	int win = 0;
	if (!iarray_end(&r)) {
		win = iarray_read(&r);
		if (r.error || !iarray_end(&r))
			return false;
	}
	*nr_pages_out = nr_pages;
	*enabled_out = (en != 0);
	if (window_out)
		*window_out = win;
	return true;
}

bool ADVLogList_Load(struct page **data)
{
	if (!data || !(*data))
		return false;
	struct iarray_reader probe;
	if (!iarray_init_reader(&probe, *data, "ADL"))
		return load_native_adv_log(*data);
	int version = iarray_read(&probe);
	if (probe.error || (version != 0 && version != 2))
		return false;

	int nr_pages = 0;
	bool loaded_enabled = true;
	int loaded_window = 0;
	bool single_voice = false;
	if (!advlog_validate_unpacked(*data, version, false, &nr_pages, &loaded_enabled, &loaded_window)) {
		if (version == 0 && advlog_validate_unpacked(*data, version, true, &nr_pages, &loaded_enabled, &loaded_window)) {
			single_voice = true;
		} else {
			WARNING("Invalid unpacked ADVLogList payload (version=%d)", version);
			return false;
		}
	}

	/* Pass 2: validated stream -> mutate live log cleanly without blank page 0 */
	struct iarray_reader r;
	iarray_init_reader(&r, *data, "ADL");
	(void)iarray_read(&r); /* version */
	(void)iarray_read(&r); /* nr_pages */

	ADVLogList_Clear();
	enabled = loaded_enabled;
	current_window = loaded_window;
	int skip_pages = nr_pages > LOG_BUFFER_SIZE ? (nr_pages - LOG_BUFFER_SIZE) : 0;

	for (int i = 0; i < nr_pages; i++) {
		int nr_lines = iarray_read(&r);
		if (i < skip_pages) {
			for (int j = 0; j < nr_lines; j++)
				advlog_skip_unpacked_string(&r);
			if (single_voice) {
				(void)iarray_read(&r);
			} else {
				int nv = iarray_read(&r);
				for (int j = 0; j < nv; j++) {
					if (version == 2)
						advlog_skip_unpacked_string(&r);
					else
						(void)iarray_read(&r);
				}
			}
			continue;
		}

		struct adv_log *log;
		if (!logs) {
			ensure_log();
			log = current_log();
		} else {
			advlog_push_new_page();
			log = current_log();
		}
		free_log(log);
		if (nr_lines == 0) {
			init_log(log);
		} else {
			log->lines = xcalloc((size_t)nr_lines, sizeof(struct string*));
			for (int j = 0; j < nr_lines; j++)
				log->lines[j] = iarray_read_string(&r);
			log->nr_lines = (unsigned)nr_lines;
		}

		if (single_voice) {
			int vno = iarray_read(&r);
			if (vno > 0) {
				log->voices = xcalloc(1, sizeof(int));
				log->voices[0] = vno;
				log->nr_voices = 1;
			}
		} else {
			int nr_voices = iarray_read(&r);
			if (nr_voices > 0) {
				if (version == 2) {
					log->voice_names = xcalloc((size_t)nr_voices, sizeof(struct string*));
					for (int j = 0; j < nr_voices; j++)
						log->voice_names[j] = iarray_read_string(&r);
				} else {
					log->voices = xcalloc((size_t)nr_voices, sizeof(int));
					for (int j = 0; j < nr_voices; j++)
						log->voices[j] = iarray_read(&r);
				}
				log->nr_voices = (unsigned)nr_voices;
			}
		}
	}
	return true;
}

#define SCENE_BUFFER_SIZE 500  // Maximum in Rance 02
static struct page **scenes = NULL;
static unsigned scene_first = 0;
static unsigned scene_last = 0;


static int try_scene_struct_no(void)
{
	if (!ain)
		return -1;
	// Translated text may use GBK while VM identifiers remain Shift-JIS.
	// Look up 画面保管_t in the selected encoding, then the original encoding.
	char sjis_name[] = "\x89\xe6\x96\xca\x95\xdb\x8a\xc7_t";
	char gbk_name[] = "\xbb\xad\xc3\xe6\xb1\xa3\xb9\xdc_t";
	int no = ain_get_struct(ain, use_gbk ? gbk_name : sjis_name);
	if (no < 0 && use_gbk)
		no = ain_get_struct(ain, sjis_name);
	// Do not cache the index across different games in an embedded host.
	return no;
}

static int scene_struct_no(void)
{
	int no = try_scene_struct_no();
	if (no < 0)
		VM_ERROR("Missing definition for struct 画面保管_t");
	return no;
}

bool ADVSceneKeeper_AddADVScene(struct page **page)
{
	assert(*page);
	assert((*page)->type == STRUCT_PAGE);
	if ((*page)->index != scene_struct_no()) {
		WARNING("Invalid struct type: %d", (*page)->index);
		return false;
	}

	if (!scenes) {
		scenes = xcalloc(SCENE_BUFFER_SIZE, sizeof(struct page*));
		scene_first = 0;
		scene_last = 0;
	} else {
		scene_last = (scene_last + 1) % SCENE_BUFFER_SIZE;
		if (scene_last == scene_first) {
			free_page(scenes[scene_first]);
			scenes[scene_first] = NULL;
			scene_first = (scene_first + 1) % SCENE_BUFFER_SIZE;
		}
	}

	// serialize
	struct iarray_writer out;
	iarray_init_writer(&out, "SCN");
	iarray_write_struct(&out, *page, false);
	scenes[scene_last] = iarray_to_page(&out);
	iarray_free_writer(&out);

	return true;
}

int ADVSceneKeeper_GetNumofADVScene(void)
{
	if (!scenes)
		return 0;
	return (scene_last - scene_first + SCENE_BUFFER_SIZE) % SCENE_BUFFER_SIZE + 1;
}

bool ADVSceneKeeper_GetADVScene(int index, struct page **page)
{
	if (!scenes || index < 0 || (unsigned)index >= ADVSceneKeeper_GetNumofADVScene())
		return false;

	unsigned i = (scene_first + index) % SCENE_BUFFER_SIZE;

	// deserialize
	struct iarray_reader in;
	if (!iarray_init_reader(&in, scenes[i], "SCN"))
		return false;

	if (*page) {
		delete_page_vars(*page);
		free_page(*page);
	}

	*page = iarray_read_struct(&in, scene_struct_no(), false);
	return !in.error;
}

void ADVSceneKeeper_Clear(void)
{
	if (!scenes)
		return;
	for (unsigned i = scene_first;; i = (i + 1) % SCENE_BUFFER_SIZE) {
		if (scenes[i])
			free_page(scenes[i]);
		if (i == scene_last)
			break;
	}
	free(scenes);
	scenes = NULL;
}

bool ADVSceneKeeper_Save(struct page **iarray)
{
	if (*iarray) {
		delete_page_vars(*iarray);
		free_page(*iarray);
	}
	// NOTE: AnteaterADVEngine.dll knows about the structure of the input;
	//       this implementation just serializes whatever it's given. Note
	//       also that the structure of 画面保管_t objects differs between games.
	struct iarray_writer w;
	iarray_init_writer(&w, "SCS");
	iarray_write(&w, 0); // version
	int nr_scenes = ADVSceneKeeper_GetNumofADVScene();
	iarray_write(&w, nr_scenes);
	for (int i = 0; i < nr_scenes; i++) {
		unsigned idx = (scene_first + i) % SCENE_BUFFER_SIZE;
		iarray_write_array(&w, scenes[idx]);
	}
	*iarray = iarray_to_page(&w);
	iarray_free_writer(&w);
	return true;
}


static bool advscene_skip_type(struct iarray_reader *r, const struct ain_type *t, int depth);

static bool advscene_skip_struct(struct iarray_reader *r, int struct_no, int depth)
{
	if (!ain || struct_no < 0 || struct_no >= ain->nr_structures || depth > 16)
		return false;
	const struct ain_struct *st = &ain->structures[struct_no];
	for (int i = 0; i < st->nr_members; i++) {
		if (!advscene_skip_type(r, &st->members[i].type, depth + 1))
			return false;
	}
	return !r->error;
}

static bool advscene_skip_type(struct iarray_reader *r, const struct ain_type *t, int depth)
{
	if (depth > 16 || r->error)
		return false;
	switch (t->data) {
	case AIN_VOID:
	case AIN_INT:
	case AIN_FLOAT:
	case AIN_BOOL:
		(void)iarray_read(r);
		return !r->error;
	case AIN_STRING:
		return advlog_skip_unpacked_string(r);
	case AIN_STRUCT:
		return advscene_skip_struct(r, t->struc, depth + 1);
	case AIN_ARRAY:
	case AIN_ARRAY_INT:
	case AIN_ARRAY_FLOAT:
	case AIN_ARRAY_STRING:
	case AIN_ARRAY_STRUCT:
	case AIN_ARRAY_BOOL: {
		int len = iarray_read(r);
		if (r->error || len < 0 || len > 1000000)
			return false;
		struct ain_type elem;
		if (t->data == AIN_ARRAY && t->array_type) {
			elem = *t->array_type;
		} else {
			elem = (struct ain_type) {
				.data = t->rank > 1 ? t->data : array_type(t->data),
				.struc = t->struc,
				.rank = t->rank - 1,
			};
		}
		for (int i = 0; i < len; i++) {
			if (!advscene_skip_type(r, &elem, depth + 1))
				return false;
		}
		return !r->error;
	}
	default:
		return false;
	}
}

/* Native PC AnteaterADVEngine / StoatSpriteEngine unpacked "ADS\0" v0/v3 loader:
 *   'A','D','S',0, i32 version(0 or 3), i32 nr_scenes, nr_scenes * raw struct 画面保管_t.
 */
static bool load_native_adv_scenes(struct page *data)
{
	struct iarray_reader r;
	if (!iarray_init_reader(&r, data, "ADS"))
		return false;
	int version = iarray_read(&r);
	if (r.error || (version != 0 && version != 3))
		return false;
	int nr_scenes = iarray_read(&r);
	if (r.error || nr_scenes < 0 || nr_scenes > 10000)
		return false;
	if (nr_scenes == 0) {
		if (!iarray_end(&r))
			return false;
		ADVSceneKeeper_Clear();
		return true;
	}

	int sno = try_scene_struct_no();
	if (sno < 0)
		return false;

	/* Pass 1: validate all scenes against 画面保管_t and record exact [start, end) slices */
	unsigned *starts = xmalloc((size_t)nr_scenes * sizeof(unsigned));
	unsigned *ends = xmalloc((size_t)nr_scenes * sizeof(unsigned));
	bool ok = true;
	for (int i = 0; i < nr_scenes; i++) {
		starts[i] = r.pos;
		if (!advscene_skip_struct(&r, sno, 0)) {
			ok = false;
			break;
		}
		ends[i] = r.pos;
	}
	if (!ok || !iarray_end(&r) || r.error) {
		free(starts);
		free(ends);
		return false;
	}

	/* Pass 2: replace live scene ring buffer with "SCN\0"-prefixed slices */
	ADVSceneKeeper_Clear();
	int start_offset = nr_scenes > SCENE_BUFFER_SIZE ? (nr_scenes - SCENE_BUFFER_SIZE) : 0;
	int scenes_to_load = nr_scenes - start_offset;
	scenes = xcalloc(SCENE_BUFFER_SIZE, sizeof(struct page*));
	scene_first = 0;
	scene_last = (unsigned)(scenes_to_load - 1);
	for (int i = 0; i < scenes_to_load; i++) {
		unsigned s0 = starts[start_offset + i];
		unsigned s1 = ends[start_offset + i];
		unsigned slen = s1 - s0;
		union vm_value dim = { .i = (int)(slen + 4) };
		struct page *p = alloc_array(1, &dim, AIN_ARRAY_INT, 0, false);
		p->values[0].i = 'S';
		p->values[1].i = 'C';
		p->values[2].i = 'N';
		p->values[3].i = 0;
		for (unsigned k = 0; k < slen; k++)
			p->values[4 + k].i = data->values[s0 + k].i;
		scenes[i] = p;
	}
	free(starts);
	free(ends);
	return true;
}

bool ADVSceneKeeper_Load(struct page **iarray)
{
	if (!iarray || !(*iarray))
		return false;

	struct iarray_reader r;
	if (!iarray_init_reader(&r, *iarray, "SCS"))
		return load_native_adv_scenes(*iarray);

	if (iarray_read(&r) != 0 || r.error) {
		WARNING("Unsupported version of ADVSceneKeeper 'SCS' data");
		return false;
	}

	int nr_scenes = iarray_read(&r);
	if (r.error || nr_scenes < 0 || nr_scenes > 10000)
		return false;

	ADVSceneKeeper_Clear();

	if (nr_scenes == 0)
		return true;

	int start_offset = 0;
	if (nr_scenes > SCENE_BUFFER_SIZE) {
		start_offset = nr_scenes - SCENE_BUFFER_SIZE;
	}

	struct ain_type type = { .data = AIN_ARRAY_INT, .struc = 0, .rank = 1 };
	for (int i = 0; i < start_offset; i++) {
		struct page *p = iarray_read_array(&r, &type);
		if (r.error) {
			if (p)
				free_page(p);
			goto error;
		}
		free_page(p);
	}

	int scenes_to_load = nr_scenes - start_offset;
	if (scenes_to_load > 0) {
		scenes = xcalloc(SCENE_BUFFER_SIZE, sizeof(struct page*));
		scene_first = 0;
		scene_last = scenes_to_load - 1;

		for (int i = 0; i < scenes_to_load; i++) {
			scenes[i] = iarray_read_array(&r, &type);
			if (r.error)
				goto error;
		}
	}

	return true;
error:
	ADVSceneKeeper_Clear();
	return false;
}

static void AnteaterADVEngine_ModuleFini(void)
{
	ADVLogList_Clear();
	ADVSceneKeeper_Clear();
	enabled = true;
	adv_string_voices = false;
	adv_has_window = false;
	current_window = 0;
}

static void AnteaterADVEngine_ADVLogList_AddText_val(struct string *text)
{
	if (!enabled || !text) return;
	struct string **line = current_line(current_log());
	string_append(line, text);
}

static void AnteaterADVEngine_ADVLogList_AddText_val_with_window(struct string *text, int window_no)
{
	if (enabled)
		current_window = window_no;
	AnteaterADVEngine_ADVLogList_AddText_val(text);
}

static void AnteaterADVEngine_ADVLogList_AddText_val_with_window_name(struct string *text, possibly_unused struct string *window_name)
{
	AnteaterADVEngine_ADVLogList_AddText_val(text);
}

static void AnteaterADVEngine_ADVLogList_AddText_with_window(struct string **text, int window_no)
{
	if (enabled)
		current_window = window_no;
	ADVLogList_AddText(text);
}

static bool returns_log_string(const struct ain_hll_function *fun)
{
	return fun->return_type.data == AIN_STRING && fun->nr_arguments == 2
		&& fun->arguments[0].type.data == AIN_INT && fun->arguments[1].type.data == AIN_INT;
}

static void *resolve_log_text(const struct ain_hll_function *fun)
{
	if (returns_log_string(fun))
		return ADVLogList_GetADVLogText_value;
	return ADVLogList_GetADVLogText;
}

static void *resolve_log_voice(const struct ain_hll_function *fun)
{
	if (returns_log_string(fun))
		return ADVLogList_GetADVLogVoice_value;
	if (fun->nr_arguments == 3 && fun->arguments[2].type.data == AIN_REF_STRING)
		return ADVLogList_GetADVLogVoice_str;
	return ADVLogList_GetADVLogVoice;
}

HLL_LIBRARY(AnteaterADVEngine,
	    HLL_EXPORT(_PreLink, AnteaterADVEngine_PreLink),
	    HLL_EXPORT(_ModuleFini, AnteaterADVEngine_ModuleFini),
	    HLL_EXPORT(ADVLogList_Clear, ADVLogList_Clear),
	    HLL_EXPORT(ADVLogList_AddText, ADVLogList_AddText),
	    HLL_EXPORT(ADVLogList_AddNewLine, ADVLogList_AddNewLine),
	    HLL_EXPORT(ADVLogList_AddNewPage, ADVLogList_AddNewPage),
	    HLL_EXPORT(ADVLogList_AddVoice, ADVLogList_AddVoice),
	    HLL_EXPORT(ADVLogList_SetEnable, ADVLogList_SetEnable),
	    HLL_EXPORT(ADVLogList_IsEnable, ADVLogList_IsEnable),
	    HLL_EXPORT(ADVLogList_GetNumofADVLog, ADVLogList_GetNumofADVLog),
	    HLL_EXPORT(ADVLogList_GetNumofADVLogText, ADVLogList_GetNumofADVLogText),
	    HLL_OVERLOAD(ADVLogList_GetADVLogText, resolve_log_text),
	    HLL_EXPORT(ADVLogList_GetNumofADVLogVoice, ADVLogList_GetNumofADVLogVoice),
	    HLL_OVERLOAD(ADVLogList_GetADVLogVoice, resolve_log_voice),
	    HLL_EXPORT(ADVLogList_Save, ADVLogList_Save),
	    HLL_EXPORT(ADVLogList_Load, ADVLogList_Load),
	    HLL_EXPORT(ADVSceneKeeper_AddADVScene, ADVSceneKeeper_AddADVScene),
	    HLL_EXPORT(ADVSceneKeeper_GetNumofADVScene, ADVSceneKeeper_GetNumofADVScene),
	    HLL_EXPORT(ADVSceneKeeper_GetADVScene, ADVSceneKeeper_GetADVScene),
	    HLL_EXPORT(ADVSceneKeeper_Clear, ADVSceneKeeper_Clear),
	    HLL_EXPORT(ADVSceneKeeper_Save, ADVSceneKeeper_Save),
	    HLL_EXPORT(ADVSceneKeeper_Load, ADVSceneKeeper_Load)
	);

static struct ain_hll_function *get_fun(int libno, const char *name)
{
	int fno = ain_get_library_function(ain, libno, name);
	return fno >= 0 ? &ain->libraries[libno].functions[fno] : NULL;
}

static void AnteaterADVEngine_PreLink(void)
{
	struct ain_hll_function *fun;
	int libno = ain_get_library(ain, "AnteaterADVEngine");
	assert(libno >= 0);

	adv_string_voices = false;
	adv_has_window = false;
	current_window = 0;
	fun = get_fun(libno, "ADVLogList_AddText");
	if (fun && fun->nr_arguments == 1 && fun->arguments[0].type.data == AIN_STRING) {
		static_library_replace(&lib_AnteaterADVEngine, "ADVLogList_AddText",
			AnteaterADVEngine_ADVLogList_AddText_val);
	} else if (fun && fun->nr_arguments == 2) {
		if (fun->arguments[1].type.data == AIN_INT)
			adv_has_window = true;
		if (fun->arguments[0].type.data == AIN_STRING && fun->arguments[1].type.data == AIN_STRING) {
			static_library_replace(&lib_AnteaterADVEngine, "ADVLogList_AddText",
				AnteaterADVEngine_ADVLogList_AddText_val_with_window_name);
		} else if (fun->arguments[0].type.data == AIN_STRING) {
			static_library_replace(&lib_AnteaterADVEngine, "ADVLogList_AddText",
				AnteaterADVEngine_ADVLogList_AddText_val_with_window);
		} else {
			static_library_replace(&lib_AnteaterADVEngine, "ADVLogList_AddText",
				AnteaterADVEngine_ADVLogList_AddText_with_window);
		}
	}

	fun = get_fun(libno, "ADVLogList_AddVoice");
	if (fun && fun->nr_arguments == 1 && fun->arguments[0].type.data == AIN_STRING) {
		adv_string_voices = true;
		static_library_replace(&lib_AnteaterADVEngine, "ADVLogList_AddVoice", ADVLogList_AddVoice_str);
	}
}
