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

#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "hll.h"
#include "plugin.h"
#include "sact.h"
#include "sprite.h"
#include "vm.h"
#include "xsystem4.h"

static const char plugin_name[] = "DrawRipple";

struct ripple {
	float x;
	float y;
	uint32_t start_time;
};

struct draw_ripple_plugin {
	struct draw_plugin p;
	float width;
	float height;
	int time;
	int clip_surface;
	int nr_ripples;
	struct ripple *ripples;
	bool pending_start;
	uint32_t timestamp;
	uint32_t *pixels;
	size_t pixels_cap;
};

static struct draw_ripple_plugin *get_draw_ripple_plugin(int surface)
{
	struct sact_sprite *sp = sact_try_get_sprite(surface);
	if (!sp)
		return NULL;
	if (!sp->plugin || sp->plugin->name != plugin_name)
		return NULL;
	return (struct draw_ripple_plugin *)sp->plugin;
}

static void DrawRipple_free(struct draw_plugin *_plugin)
{
	struct draw_ripple_plugin *plugin = (struct draw_ripple_plugin *)_plugin;
	free(plugin->pixels);
	free(plugin->ripples);
	free(plugin);
}

static void draw_point(uint32_t *pixels, int w, int h, int x, int y)
{
	if (x < 0 || x >= w || y < 0 || y >= h)
		return;
	pixels[(size_t)y * w + x] = 0xffffffff;
}

static void draw_ellipse(uint32_t *pixels, int dst_w, int dst_h, int cx, int cy, int rx, int ry)
{
	// Midpoint Ellipse Algorithm.
	if (rx <= 0 || ry <= 0)
		return;
	const int64_t rx2 = (int64_t)rx * rx;
	const int64_t ry2 = (int64_t)ry * ry;
	int x = 0;
	int y = ry;
	int64_t px = 0;
	int64_t py = 2 * rx2 * y;

	// Region 1
	int64_t p = ry2 - (rx2 * ry) + (0.25 * rx2);
	while (px < py) {
		draw_point(pixels, dst_w, dst_h, cx + x, cy + y);
		draw_point(pixels, dst_w, dst_h, cx - x, cy + y);
		draw_point(pixels, dst_w, dst_h, cx + x, cy - y);
		draw_point(pixels, dst_w, dst_h, cx - x, cy - y);
		x++;
		px += 2 * ry2;
		if (p < 0) {
			p += ry2 + px;
		} else {
			y--;
			py -= 2 * rx2;
			p += ry2 + px - py;
		}
	}

	// Region 2
	p = ry2 * (x + 0.5) * (x + 0.5) + rx2 * (y - 1) * (y - 1) - rx2 * ry2;
	while (y > 0) {
		draw_point(pixels, dst_w, dst_h, cx + x, cy + y);
		draw_point(pixels, dst_w, dst_h, cx - x, cy + y);
		draw_point(pixels, dst_w, dst_h, cx + x, cy - y);
		draw_point(pixels, dst_w, dst_h, cx - x, cy - y);
		y--;
		py -= 2 * rx2;
		if (p > 0) {
			p += rx2 - py;
		} else {
			x++;
			px += 2 * ry2;
			p += rx2 - py + px;
		}
	}
	draw_point(pixels, dst_w, dst_h, cx + rx, cy);
	draw_point(pixels, dst_w, dst_h, cx - rx, cy);
}

static void start_ripples(struct draw_ripple_plugin *plugin, struct sact_sprite *sp)
{
	// Sprite bounds may lag behind the texture, or both may still be empty.
	int w = sp->rect.w > 0 ? sp->rect.w : sp->texture.w;
	int h = sp->rect.h > 0 ? sp->rect.h : sp->texture.h;
	plugin->pending_start = w <= 0 || h <= 0;
	if (plugin->pending_start || plugin->nr_ripples <= 0)
		return;

	plugin->ripples = xcalloc(plugin->nr_ripples, sizeof(*plugin->ripples));
	uint32_t now = (uint32_t)vm_time();
	for (int i = 0; i < plugin->nr_ripples; i++) {
		plugin->ripples[i].x = rand() % w;
		plugin->ripples[i].y = rand() % h;
		plugin->ripples[i].start_time = now - rand() % plugin->time;
	}
}

static void DrawRipple_update(struct sact_sprite *sp)
{
	struct draw_ripple_plugin *plugin = (struct draw_ripple_plugin *)sp->plugin;
	if (plugin->pending_start)
		start_ripples(plugin, sp);
	if (!plugin->ripples)
		return;
	uint32_t timestamp = (uint32_t)vm_time();
	if (timestamp - plugin->timestamp < 16)
		return;
	plugin->timestamp = timestamp;

	struct texture *dst = sprite_get_texture(sp);
	if (!dst || dst->w <= 0 || dst->h <= 0)
		return;
	if ((size_t)dst->w > SIZE_MAX / sizeof(uint32_t) / (size_t)dst->h)
		return;
	size_t needed = (size_t)dst->w * (size_t)dst->h;
	if (needed > plugin->pixels_cap) {
		free(plugin->pixels);
		plugin->pixels = xmalloc(needed * sizeof(uint32_t));
		plugin->pixels_cap = needed;
	}
	uint32_t *pixels = plugin->pixels;
	memset(pixels, 0, needed * sizeof(uint32_t));
	for (int i = 0; i < plugin->nr_ripples; i++) {
		struct ripple *r = &plugin->ripples[i];
		uint32_t elapsed = timestamp - r->start_time;
		if (elapsed >= (uint32_t)plugin->time) {
			r->x = rand() % dst->w;
			r->y = rand() % dst->h;
			r->start_time = timestamp - elapsed % plugin->time;
			continue;
		}
		float rate = (float)elapsed / plugin->time;
		draw_ellipse(pixels, dst->w, dst->h, r->x, r->y, plugin->width * rate, plugin->height * rate);
	}
	gfx_update_texture_with_pixels(dst, pixels);
	if (plugin->clip_surface >= 0) {
		struct sact_sprite *clip_sp = sact_try_get_sprite(plugin->clip_surface);
		if (clip_sp) {
			struct texture *clip = sprite_get_texture(clip_sp);
			gfx_blend_da_daxsa(dst, 0, 0, clip, 0, 0, clip->w, clip->h);
		}
	}
	sprite_dirty(sp);
}

static cJSON *DrawRipple_to_json(struct sact_sprite *sp, bool verbose)
{
	struct draw_ripple_plugin *plugin = (struct draw_ripple_plugin *)sp->plugin;
	cJSON *obj = cJSON_CreateObject();
	cJSON_AddStringToObject(obj, "name", plugin->p.name);
	cJSON_AddNumberToObject(obj, "width", plugin->width);
	cJSON_AddNumberToObject(obj, "height", plugin->height);
	cJSON_AddNumberToObject(obj, "time", plugin->time);
	cJSON_AddNumberToObject(obj, "clip_surface", plugin->clip_surface);
	cJSON_AddNumberToObject(obj, "nr_ripples", plugin->nr_ripples);
	cJSON_AddBoolToObject(obj, "started", !!plugin->ripples);
	return obj;
}

static int DrawRipple_Init(int surface)
{
	struct sact_sprite *sp = sact_get_sprite(surface);
	if (!sp) {
		WARNING("DrawRipple.Init: invalid surface %d", surface);
		return 0;
	}
	struct draw_ripple_plugin *plugin = xcalloc(1, sizeof(struct draw_ripple_plugin));
	plugin->p.name = plugin_name;
	plugin->p.free = DrawRipple_free;
	plugin->p.update = DrawRipple_update;
	plugin->p.to_json = DrawRipple_to_json;
	plugin->width = 6;
	plugin->height = 3;
	plugin->time = 100;
	plugin->clip_surface = -1;
	plugin->nr_ripples = 384;
	sprite_bind_plugin(sp, &plugin->p);
	return 1;
}

static void DrawRipple_Release(int surface)
{
	if (!get_draw_ripple_plugin(surface))
		return;
	sprite_bind_plugin(sact_get_sprite(surface), NULL);
}

static void DrawRipple_SetNumof(int surface, int numof)
{
	struct draw_ripple_plugin *plugin = get_draw_ripple_plugin(surface);
	if (!plugin || plugin->ripples)
		return;
	plugin->nr_ripples = numof > 0 ? numof : 0;
}

static void DrawRipple_SetSize(int surface, float width, float height)
{
	struct draw_ripple_plugin *plugin = get_draw_ripple_plugin(surface);
	// Bound the fourth-order products in the midpoint calculation.
	if (!plugin || !isfinite(width) || !isfinite(height) ||
	    width < 0 || height < 0 || width > INT16_MAX || height > INT16_MAX)
		return;
	plugin->width = width;
	plugin->height = height;
}

static void DrawRipple_SetTime(int surface, int time)
{
	struct draw_ripple_plugin *plugin = get_draw_ripple_plugin(surface);
	if (!plugin || time <= 0)
		return;
	plugin->time = time;
}

//void DrawRipple_SetSpeed(int nSurface, float fSpeed);

static void DrawRipple_SetClipAMap(int surface, int clip_surface)
{
	struct draw_ripple_plugin *plugin = get_draw_ripple_plugin(surface);
	if (!plugin)
		return;
	plugin->clip_surface = clip_surface;
}

static void DrawRipple_Start(int surface)
{
	struct draw_ripple_plugin *plugin = get_draw_ripple_plugin(surface);
	if (!plugin || plugin->ripples || plugin->nr_ripples <= 0)
		return;
	start_ripples(plugin, sact_get_sprite(surface));
}

HLL_LIBRARY(DrawRipple,
	    HLL_EXPORT(Init, DrawRipple_Init),
	    HLL_EXPORT(Release, DrawRipple_Release),
	    HLL_EXPORT(SetNumof, DrawRipple_SetNumof),
	    HLL_EXPORT(SetSize, DrawRipple_SetSize),
	    HLL_EXPORT(SetTime, DrawRipple_SetTime),
	    HLL_TODO_EXPORT(SetSpeed, DrawRipple_SetSpeed),
	    HLL_EXPORT(SetClipAMap, DrawRipple_SetClipAMap),
	    HLL_EXPORT(Start, DrawRipple_Start)
	    );
