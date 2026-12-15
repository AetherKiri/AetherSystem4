// SPDX-License-Identifier: GPL-2.0-or-later
#include "render_test.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "gfx/gfx.h"
#include "xsystem4.h"

#ifndef RENDER_TEST_WARMUP_MS
#define RENDER_TEST_WARMUP_MS 2000
#endif
#ifndef RENDER_TEST_DURATION_MS
#define RENDER_TEST_DURATION_MS 15000
#endif

// Fixed artwork and particle seeds across resolutions. The main framebuffer
// and all quad coverage scale with the selected logical resolution.
enum { W = 1600, H = 900, MARGIN = 96, LAND = W + 2 * MARGIN, LAKE = 616, TILE = 96 };
enum { SKY, MOUNTAINS, SHRINE, FIRE, PETAL, TEXTURE_COUNT };

static float noise(uint32_t n)
{
	n = (n ^ (n >> 16)) * 0x7feb352du;
	n = (n ^ (n >> 15)) * 0x846ca68bu;
	return (n >> 8) / 16777216.f;
}

static Color mix(Color a, Color b, float t)
{
	t = fminf(1, fmaxf(0, t));
	return COLOR(a.r + t * (b.r - a.r), a.g + t * (b.g - a.g), a.b + t * (b.b - a.b), 255);
}

static void paint_sky(Color *pixels)
{
	const Color indigo = COLOR(12, 18, 55, 255), violet = COLOR(82, 76, 151, 255);
	const Color peach = COLOR(255, 165, 151, 255), ivory = COLOR(255, 247, 210, 255);
	for (int y = 0; y < H; y++) {
		Color c = y < 355 ? mix(indigo, violet, y / 355.f)
			: mix(violet, peach, (y - 355) / 245.f);
		float ripple = noise(y) - .5f;
		if (y >= LAKE)
			c = mix(violet, indigo, (y - LAKE) / 295.f + ripple * .11f);
		for (int x = 0; x < W; x++) {
			float dx = x - 1120, dy = y - 217;
			float r2 = dx * dx + dy * dy;
			Color p = c;
			if (y >= LAKE) {
				float streak = fabsf(dx + ripple * 125) / (25 + (y - LAKE) * .46f);
				p = mix(c, peach, (.25f + ripple) * (1 - fminf(streak, 1)));
			} else if (r2 < 72 * 72) {
				p = mix(ivory, peach, (dy + 72) / 410.f);
			} else {
				p = mix(c, ivory, 3200.f / (r2 + 1200.f));
			}
			pixels[y * W + x] = p;
		}
	}
	for (int i = 1; i <= 480; i++) {
		int x = 4 + noise(i) * (W - 8), y = 4 + noise(i + 500) * 465;
		Color *star = pixels + y * W + x;
		*star = mix(*star, ivory, .2f + .8f * noise(i + 1000));
		if (i % 16 == 0) {
			for (int d = 1; d <= 3; d++) {
				Color ray = mix(star[4], ivory, .55f / d);
				star[d] = star[-d] = star[d * W] = star[-d * W] = ray;
			}
		}
	}
}

// A broken snow line and alternating lit facets trace the slopes down to the lake.
static void paint_mountains(Color *pixels)
{
	const Color mist = COLOR(159, 124, 166, 255), shadow = COLOR(52, 55, 115, 255);
	for (int x = 0; x < LAND; x++) {
		float dx = x - MARGIN - 585;
		float slope = fmaxf(0, fabsf(dx) - 32);
		float peak = 266 + slope * .98f / (1 + slope * .001f) + 3 * sinf(x * .055f) + noise(x) * 3;
		float snow = 351 + 13 * sinf(x * .062f) + 8 * sinf(x * .157f) + noise(x) * 12;
		float ridge = 509 + 32 * sinf(x * .012f) + 14 * sinf(x * .032f) + noise(x) * 5;
		float shore = 576 + 24 * sinf(x * .009f) + 6 * sinf(x * .07f) - noise(x + 4) * 9;
		for (int y = 262; y < LAKE; y++) {
			Color p;
			if (y >= shore)
				p = COLOR(39, 43, 91, 255);
			else if (y >= ridge)
				p = mix(COLOR(84, 74, 133, 255), mist, (y - ridge) / 146.f);
			else if (y >= peak) {
				float facet = dx / (y - 151);
				float sun = .4f + .35f * facet + .27f * sinf(17 * facet) + .13f * sinf(53 * facet);
				if (y < snow)
					p = mix(COLOR(161, 164, 223, 255), COLOR(255, 207, 199, 255), sun);
				else
					p = mix(mix(shadow, COLOR(127, 107, 166, 255), sun), mist, (y - 355) / 183.f);
			} else {
				continue;
			}
			pixels[y * LAND + x] = p;
		}
		if (noise(x + 870) > .91f)
			pixels[(608 + (int)(noise(x) * 6)) * LAND + x] = COLOR(255, 205, 128, 255);
	}
	// Mirror the shoreline in thin, horizontally displaced bands of water.
	for (int y = LAKE; y < H; y++) {
		int offset = (noise(y + 321) - .5f) * 88;
		int source = LAKE - 1 - (y - LAKE) * 6 / 5;
		for (int x = 44; x < LAND - 44; x++) {
			Color p = pixels[source * LAND + x + offset];
			if (p.a) {
				p.a = (H - y) * (.28f + .17f * noise(y));
				pixels[y * LAND + x] = p;
			}
		}
	}
}

static void paint_shrine(Color *pixels)
{
	const Color ink = COLOR(12, 17, 48, 255), red = COLOR(158, 52, 65, 255);
	for (int x = 0; x < LAND; x++) {
		int dx = abs(x - MARGIN - 1260);
		int ground = 927 - abs(x - LAND / 2) / 4 + 13 * sinf(.018f * x) - 8 * noise(x);
		int roof = 426 - dx * dx / 1050;
		int pine = (x < 395 || x > LAND - 265) ? 40 + 186 * noise(x / 39) : 0;
		for (int y = 380; y < H; y++) {
			int post = abs(dx - 105 - (y - 440) / 32);
			int branch = y - ground + pine;
			Color p;
			if (y >= ground || (branch > 0 && abs(x % 39 - 19) * 12 < branch + 3 * (branch % 19)))
				p = ink;
			else if (dx < 194 && y >= roof && y < roof + 14)
				p = ink;
			else if ((dx < 180 && y >= roof + 14 && y < roof + 31)
					|| (dx < 151 && y >= 492 && y < 509)
					|| (dx < 13 && y >= 451 && y < 495))
				p = red;
			else if (post < 13 && y > 441)
				p = post < 9 && y < 737 ? COLOR(100, 36, 62, 255) : ink;
			else
				continue;
			pixels[y * LAND + x] = p;
		}
	}
}

static void paint_light(Color *pixels, bool petal)
{
	for (int y = 0; y < TILE; y++) {
		for (int x = 0; x < TILE; x++) {
			float u = (x + .5f) * (2.f / TILE) - 1;
			float v = (y + .5f) * (2.f / TILE) - 1;
			float r2 = u * u + v * v;
			float glow = fmaxf(0, (1 - r2) / (1 + 10 * r2));
			float edge = petal ? 12 * u * u + 4 * v * v + fmaxf(0, v - 4 * fabsf(u)) : 95 * r2;
			float core = fminf(1, fmaxf(0, (1 - edge) * 3));
			Color c = petal ? COLOR(255, 123, 183, 255) : COLOR(255, 165, 53, 255);
			c = mix(c, COLOR(255, 245, 218, 255), core);
			c.a = 255 * core + (1 - core) * 111 * glow;
			pixels[y * TILE + x] = c;
		}
	}
}

static bool make_textures(Texture *textures)
{
	Color *pixels = calloc(LAND * H, sizeof(*pixels));
	if (!pixels)
		return false;
	// Check only texture upload failures, not stale GL initialization errors.
	for (int i = 0; i < 16 && glGetError() != GL_NO_ERROR; i++) {}
	paint_sky(pixels);
	gfx_init_texture_with_pixels(&textures[SKY], W, H, pixels);
	memset(pixels, 0, LAND * H * sizeof(*pixels));
	paint_mountains(pixels);
	gfx_init_texture_with_pixels(&textures[MOUNTAINS], LAND, H, pixels);
	memset(pixels, 0, LAND * H * sizeof(*pixels));
	paint_shrine(pixels);
	gfx_init_texture_with_pixels(&textures[SHRINE], LAND, H, pixels);
	for (int i = FIRE; i <= PETAL; i++) {
		paint_light(pixels, i == PETAL);
		gfx_init_texture_with_pixels(&textures[i], TILE, TILE, pixels);
	}
	free(pixels);
	return glGetError() == GL_NO_ERROR;
}

static void draw(Texture *t, float x, float y, float w, float h, float angle)
{
	float scale = config.view_height / (float)H;
	float c = cosf(angle), s = sinf(angle);
	struct gfx_vertex vertices[4];
	for (int i = 0; i < 4; i++) {
		float u = i % 2, v = i / 2;
		float dx = (u - .5f) * w, dy = (v - .5f) * h;
		vertices[i] = (struct gfx_vertex){
			(x + c * dx - s * dy) * scale, (y + s * dx + c * dy) * scale,
			0, 1, u * t->w, v * t->h
		};
	}
	gfx_render_quadrilateral(t, vertices);
}

static void draw_scene(Texture *t, int count, float time)
{
	float pan = sinf(time * .24f);
	gfx_clear();
	draw(&t[SKY], W / 2, H / 2, W, H, 0);
	draw(&t[MOUNTAINS], W / 2 + 25 * pan, H / 2, LAND, H, 0);
	for (int i = 0; i < count; i++) {
		if (i == count / 2)
			draw(&t[SHRINE], W / 2 + 92 * pan, H / 2, LAND, H, 0);
		bool petal = i % 3 == 0;
		float depth = (i + 1.f) / count;
		float phase = 19 * i + time * (1 + noise(i + 8));
		float fall = time * (24 + 84 * depth);
		float x = 53 * sinf(phase * .54f) + fmodf(1931 * noise(i + 1) + .6f * fall, W + 144) - 72;
		float y = fmodf(1044 * noise(i + 755) + fall, H + 144) - 72;
		float size = 19 + 65 * depth * depth;
		if (petal) {
			draw(&t[PETAL], x, y, size * (.64f + .38f * sinf(phase)), size, phase * .8f);
		} else {
			size *= 1 + .34f * sinf(phase);
			draw(&t[FIRE], x, H - y, size, size, 0);
		}
	}
}

// The regular event handler routes quit through the VM and game save hooks.
// A background transition invalidates the measurement, so stop immediately.
static bool interrupted(void)
{
	SDL_Event event;
	while (SDL_PollEvent(&event)) {
		switch (event.type) {
		case SDL_APP_WILLENTERBACKGROUND:
		case SDL_APP_DIDENTERBACKGROUND:
		case SDL_APP_TERMINATING:
		case SDL_RENDER_DEVICE_RESET:
		case SDL_RENDER_TARGETS_RESET:
		case SDL_QUIT:
			return true;
		case SDL_KEYDOWN:
			if (event.key.keysym.sym == SDLK_ESCAPE || event.key.keysym.sym == SDLK_AC_BACK)
				return true;
			break;
		case SDL_WINDOWEVENT:
			if (event.window.event == SDL_WINDOWEVENT_CLOSE || event.window.event == SDL_WINDOWEVENT_MINIMIZED)
				return true;
			if (event.window.event == SDL_WINDOWEVENT_SIZE_CHANGED)
				gfx_update_screen_scale();
			break;
		}
	}
	return !SDL_GL_GetCurrentContext();
}

static int measure(Texture *textures, int count, void (*on_sample)(int64_t))
{
	const uint32_t generation = gfx_main_surface()->ctx_gen;
	int64_t first = -1, start = -1, previous = -1;
#ifndef __ANDROID__
	uint64_t origin = SDL_GetPerformanceCounter(), frequency = SDL_GetPerformanceFrequency();
#endif
	Uint32 begin = SDL_GetTicks(), last_ok = begin;
	while (!interrupted()) {
		Uint32 tick = SDL_GetTicks();
		if (tick - begin > RENDER_TEST_WARMUP_MS + RENDER_TEST_DURATION_MS + 5000)
			break;
		draw_scene(textures, count, (tick - begin) / 1000.f);
		// A GL reset can invalidate the artwork during a draw. Never score
		// the faster, empty frames that would follow a failed texture remap.
		for (int i = 0; i < TEXTURE_COUNT; i++) {
			if (!textures[i].handle)
				return 1;
		}
		gfx_swap();
		// A context rebuild invalidates both the workload and the validated target.
		if (gfx_main_surface()->ctx_gen != generation)
			return 1;
#ifdef __ANDROID__
		// Use the HUD's presentation timestamp, before any post-swap pacing wait.
		int64_t now = gfx_android_last_swap_ns() / 1000;
#else
		int64_t now = (SDL_GetPerformanceCounter() - origin) * 1000000 / frequency;
#endif
		gfx_mark_frame_presented();
		if (!gfx_consume_frame_presented()) {
			if (SDL_GetTicks() - last_ok > 2000)
				break;
			SDL_Delay(8);
			continue;
		}
		last_ok = SDL_GetTicks();
		if (first < 0)
			first = now;
		if (start < 0) {
			if (now - first >= RENDER_TEST_WARMUP_MS * 1000LL)
				start = now;
		} else {
			if (now <= previous)
				break;
			on_sample(now - previous);
			if (now - start >= RENDER_TEST_DURATION_MS * 1000LL)
				return interrupted() ? 1 : 0;
		}
		previous = now;
	}
	return 1;
}

int render_test_run(int height, int sprite_count, void (*on_sample)(int64_t interval_us))
{
	if (!on_sample || (height != 720 && height != 1080 && height != 1440)
			|| (sprite_count != 24 && sprite_count != 96 && sprite_count != 384))
		return 1;

	config.game_name = "AliceHub";
	config.game_dir = ".";
	config.view_width = height * 16 / 9;
	config.view_height = height;
	if (gfx_init() != 0 || !SDL_GL_GetCurrentContext())
		return 1;

	Texture textures[TEXTURE_COUNT] = {0};
	int result = 1;
	// gfx_init leaves the offscreen scene target bound. A nonzero texture name
	// alone does not guarantee that the GPU allocated the requested resolution.
	GLint target = 0;
	glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &target);
	if (target && glCheckFramebufferStatus(GL_DRAW_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE &&
	    make_textures(textures))
		result = measure(textures, sprite_count, on_sample);
	if (SDL_GL_GetCurrentContext()) {
		for (int i = 0; i < TEXTURE_COUNT; i++)
			gfx_delete_texture(&textures[i]);
#ifdef __ANDROID__
		// Desktop gfx_init registers gfx_fini with atexit.
		gfx_fini();
#endif
	}
	return result;
}
