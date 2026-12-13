/* Copyright (C) 2026 kichikuou <KichikuouChrome@gmail.com>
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

#include <stdint.h>
#include <string.h>
#include <zlib.h>
#include "system4/zlib.h"

#ifdef HAVE_LIBDEFLATE

#undef LIBDEFLATE_DLL
#include <libdeflate.h>

bool zlib_decompress(void *dst, size_t dst_capacity, const void *src, size_t src_len,
		size_t *actual_len_out)
{
	struct libdeflate_decompressor *dec = libdeflate_alloc_decompressor();
	if (!dec)
		return false;
	enum libdeflate_result r =
		libdeflate_zlib_decompress(dec, src, src_len, dst, dst_capacity, actual_len_out);
	libdeflate_free_decompressor(dec);
	return r == LIBDEFLATE_SUCCESS;
}

size_t zlib_compress(void *dst, size_t dst_len, const void *src, size_t src_len, int compression_level)
{
	struct libdeflate_compressor *comp =
		libdeflate_alloc_compressor(compression_level);
	if (!comp)
		return 0;
	size_t len = libdeflate_zlib_compress(comp, src, src_len, dst, dst_len);
	libdeflate_free_compressor(comp);
	return len;
}

size_t zlib_compress_bound(size_t src_len)
{
	return libdeflate_zlib_compress_bound(NULL, src_len);
}

#else // !HAVE_LIBDEFLATE

bool zlib_decompress(void *dst, size_t dst_capacity, const void *src, size_t src_len,
		size_t *actual_len_out)
{
	unsigned long actual_len = dst_capacity;
	if (uncompress(dst, &actual_len, src, src_len) != Z_OK)
		return false;
	*actual_len_out = actual_len;
	return true;
}

size_t zlib_compress(void *dst, size_t dst_len, const void *src, size_t src_len, int compression_level)
{
	unsigned long len = dst_len;
	if (compress2(dst, &len, src, src_len, compression_level) != Z_OK)
		return 0;
	return len;
}

size_t zlib_compress_bound(size_t src_len)
{
	return compressBound(src_len);
}

#endif // HAVE_LIBDEFLATE

bool zlib_decompress_exact(void *dst, size_t dst_len, const void *src, size_t src_len)
{
	size_t actual_len;
	return zlib_decompress(dst, dst_len, src, src_len, &actual_len)
		&& actual_len == dst_len;
}

bool zlib_compress_stream(const void *src, size_t src_len, int compression_level,
		zlib_stream_sink sink, void *userdata)
{
	if (!sink || (!src && src_len > 0))
		return false;

	int level = compression_level;
	if (level < -1)
		level = Z_DEFAULT_COMPRESSION;
	else if (level > 9)
		level = 9;

	z_stream zs;
	memset(&zs, 0, sizeof(zs));
	if (deflateInit(&zs, level) != Z_OK)
		return false;

	static const uint8_t empty_byte = 0;
	const uint8_t *in = (const uint8_t *)src;
	size_t remaining = src_len;
	uint8_t outbuf[16384];
	const size_t max_in_chunk = 16u * 1024u * 1024u;
	bool ok = true;

	while (ok) {
		size_t feed = remaining > max_in_chunk ? max_in_chunk : remaining;
		int flush = (feed == remaining) ? Z_FINISH : Z_NO_FLUSH;
		zs.next_in = feed ? (Bytef *)in : (Bytef *)&empty_byte;
		zs.avail_in = (uInt)feed;
		in += feed;
		remaining -= feed;

		for (;;) {
			zs.next_out = outbuf;
			zs.avail_out = (uInt)sizeof(outbuf);
			int rc = deflate(&zs, flush);
			if (rc != Z_OK && rc != Z_STREAM_END && rc != Z_BUF_ERROR) {
				ok = false;
				break;
			}
			size_t produced = sizeof(outbuf) - zs.avail_out;
			if (produced > 0 && !sink(outbuf, produced, userdata)) {
				ok = false;
				break;
			}
			if (flush == Z_FINISH) {
				if (rc == Z_STREAM_END)
					goto done;
				if (rc == Z_BUF_ERROR && produced == 0) {
					ok = false;
					break;
				}
			} else if (zs.avail_in == 0 && zs.avail_out > 0) {
				break;
			}
		}
	}

done:
	deflateEnd(&zs);
	return ok;
}
