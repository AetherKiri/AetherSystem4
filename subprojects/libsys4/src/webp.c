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

#include <stdlib.h>
#include <string.h>
#include <webp/decode.h>

#include "system4.h"
#include "system4/ald.h"
#include "system4/cg.h"
#include "system4/file.h"
#include "system4/webp.h"

#include "little_endian.h"

bool webp_checkfmt(const uint8_t *data)
{
	if (!data)
		return false;
	if (data[0] != 'R' || data[1] != 'I' || data[2] != 'F' || data[3] != 'F')
		return false;
	if (data[8] != 'W' || data[9] != 'E' || data[10] != 'B' || data[11] != 'P')
		return false;
	return true;
}

static void webp_init_metrics(struct cg_metrics *m)
{
	m->x = 0;
	m->y = 0;
	m->bpp = 24;
	m->has_pixel = true;
	m->has_alpha = true; // FIXME
	m->pixel_pitch = m->w * 3;
	m->alpha_pitch = 1;
}

void webp_get_metrics(uint8_t *data, size_t size, struct cg_metrics *m)
{
	m->w = 0;
	m->h = 0;
	if (!data || !WebPGetInfo(data, size, &m->w, &m->h) ||
	    m->w <= 0 || m->h <= 0 || m->w > 32768 || m->h > 32768) {
		memset(m, 0, sizeof(*m));
		return;
	}
	webp_init_metrics(m);
}

// Some AFA releases store a filename in place of the four-byte CG id.
// The RIFF size still counts a 12-byte OVER, even for a longer name.
// A second 12-byte chunk may follow it. Never search compressed pixels.
static const uint8_t *get_over_chunk(const uint8_t *data, size_t size)
{
	if (size < 20)
		return NULL;
	size_t riff_size = (uint32_t)LittleEndian_getDW(data, 4);
	if (riff_size <= size - 8) {
		size_t end = riff_size + 8;
		for (size_t tail = 0; tail <= 12 && end >= 32 + tail; tail += 12) {
			size_t pos = end - 12 - tail;
			if (memcmp(data + pos, "OVER", 4))
				continue;
			size_t len = (uint32_t)LittleEndian_getDW(data + pos, 4);
			size_t avail = size - pos - 8 - tail;
			if (len && len <= avail && avail - len <= 1)
				return data + pos;
		}
	}
	// Older numeric trailers can also live outside the RIFF bounds.
	for (size_t tail = 12; tail <= 24 && size >= tail + 8; tail += 12) {
		const uint8_t *p = data + size - tail;
		if (!memcmp(p, "OVER", 4) && LittleEndian_getDW(p, 4) == 4)
			return p;
	}
	return NULL;
}

static struct cg *load_webp_base(struct archive *ar, const uint8_t *over)
{
	size_t len = (uint32_t)LittleEndian_getDW(over, 4);
	if (len == 4) {
		int base = LittleEndian_getDW(over, 8);
		if (base <= 0)
			return NULL;
		return cg_has_base_loader_by_id() ? cg_load_base_by_id(ar, base) : cg_load(ar, base - 1);
	}
	const char *name = (const char *)over + 8;
	if (len && !name[len - 1])
		len--;
	if (!len || len > 4096 || memchr(name, 0, len))
		return NULL;
	return cg_load_base_by_name_bytes(ar, name, len);
}

void webp_extract(uint8_t *data, size_t size, struct cg *cg, struct archive *ar)
{
	static _Thread_local int over_depth = 0;

	int info_w = 0, info_h = 0;
	if (!data || !WebPGetInfo(data, size, &info_w, &info_h) ||
	    info_w <= 0 || info_h <= 0 || info_w > 32768 || info_h > 32768) {
		WARNING("Invalid WebP header or dimensions");
		return;
	}

	// Evenicle chains up to nine named references. Resolve the base first
	// so recursive calls do not retain a decoded RGBA buffer at every level.
	const uint8_t *over = ar ? get_over_chunk(data, size) : NULL;
	struct cg *base_cg = NULL;
	if (over) {
		if (over_depth >= 16) {
			WARNING("webp base CG recursion depth exceeded (%d)", over_depth);
		} else {
			over_depth++;
			base_cg = load_webp_base(ar, over);
			over_depth--;
			if (!base_cg)
				WARNING("failed to load webp base CG");
		}
	}

	cg->pixels = WebPDecodeRGBA(data, size, &cg->metrics.w, &cg->metrics.h);
	if (!cg->pixels || cg->metrics.w != info_w || cg->metrics.h != info_h) {
		WebPFree(cg->pixels);
		cg->pixels = NULL;
		if (base_cg)
			cg_free(base_cg);
		return;
	}
	webp_init_metrics(&cg->metrics);
	cg->type = ALCG_WEBP;

	if (!base_cg)
		return;
	if (base_cg->metrics.w != cg->metrics.w || base_cg->metrics.h != cg->metrics.h) {
		WARNING("webp base CG dimensions don't match: (%d,%d) / (%d,%d)",
		        base_cg->metrics.w, base_cg->metrics.h, cg->metrics.w, cg->metrics.h);
		cg_free(base_cg);
		return;
	}

	// mask alpha color
	uint8_t *pixels = cg->pixels;
	uint8_t *base_pixels = base_cg->pixels;
	size_t stride = (size_t)cg->metrics.w * 4;
	for (int row = 0; row < cg->metrics.h; row++) {
		for (int x = 0; x < cg->metrics.w; x++) {
			size_t p = (size_t)row * stride + (size_t)x * 4;
			if (pixels[p] == 255 && pixels[p+1] == 0 && pixels[p+2] == 255) {
				pixels[p+0] = base_pixels[p+0];
				pixels[p+1] = base_pixels[p+1];
				pixels[p+2] = base_pixels[p+2];
				pixels[p+3] = base_pixels[p+3];
			}
		}
	}

	cg_free(base_cg);
}

#include <stdio.h>
#include <string.h>
#include <errno.h>
#include <webp/encode.h>

int webp_write(struct cg *cg, FILE *f)
{
	uint8_t *out = NULL;
	size_t len = WebPEncodeLosslessRGBA(cg->pixels, cg->metrics.w, cg->metrics.h, cg->metrics.w*4, &out);
	if (!len || !out) {
		WebPFree(out);
		return 0;
	}
	if (fwrite(out, len, 1, f) != 1) {
		WARNING("webp_write: %s", strerror(errno));
		WebPFree(out);
		return 0;
	}
	WebPFree(out);
	return 1;
}

void webp_save(const char *path, uint8_t *pixels, int w, int h, bool alpha)
{
	size_t len;
	uint8_t *output = NULL;
	FILE *f = file_open_utf8(path, "wb");
	if (!f) {
		WARNING("fopen failed: %s", strerror(errno));
		return;
	}
	if (alpha) {
		len = WebPEncodeLosslessRGBA(pixels, w, h, w*4, &output);
	} else {
		len = WebPEncodeLosslessRGB(pixels, w, h, w*3, &output);
	}
	if (!len || !output) {
		fclose(f);
		WebPFree(output);
		return;
	}
	if (!fwrite(output, len, 1, f))
		WARNING("fwrite failed: %s", strerror(errno));
	fclose(f);
	WebPFree(output);
}
