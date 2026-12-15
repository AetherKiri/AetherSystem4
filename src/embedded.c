/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Reuse the upstream config parser without the standalone command-line loop. */
#define main xsystem4_cli_main
#include "system4.c"
#undef main
#include "embedded.h"
#include "modifier.h"
#include "vm/page.h"
#include <setjmp.h>
#include <pthread.h>

void xsystem4_vm_shutdown(void);
void xsystem4_libraries_destroy(void);
void asset_manager_fini(void);
void audio_end_session(void);
void gfx_font_fini(void);
void input_reset(void);

static _Thread_local const struct xsystem4_host *embedded_host;
static _Thread_local jmp_buf embedded_exit;
static _Thread_local int embedded_exit_code;
static _Thread_local int cleanup_stage;
static _Thread_local bool vm_running;

void xsystem4_host_vm_started(void) { vm_running = true; }
void xsystem4_host_vm_closed(void) { vm_running = false; }

void xsystem4_host_game_exit(int code)
{
	if (embedded_host && embedded_host->game_exit)
		embedded_host->game_exit(embedded_host->user, code);
}

_Noreturn void xsystem4_host_exit(int code)
{
	if (!embedded_host)
		pthread_exit(NULL);
	embedded_exit_code = code;
	longjmp(embedded_exit, 1);
}

int xsystem4_host_encoding_override(void)
{
	return embedded_host ? embedded_host->fixed_encoding - 1 : -1;
}

void xsystem4_host_checkpoint(void)
{
	if (embedded_host && cleanup_stage == 0 &&
			embedded_host->checkpoint(embedded_host->user))
		xsystem4_host_exit(0);
}

int xsystem4_host_poll_event(SDL_Event *event)
{
	xsystem4_host_checkpoint();
	return embedded_host->poll_event(embedded_host->user, event);
}

void xsystem4_host_mouse_position(int *x, int *y, int set)
{
	embedded_host->mouse_position(embedded_host->user, x, y, set);
}

void xsystem4_host_text_input(int active)
{
	if (embedded_host && embedded_host->text_input)
		embedded_host->text_input(embedded_host->user, active);
}

int xsystem4_host_message_box(const char *title, const char *message, int yes_no)
{
	if (cleanup_stage || !embedded_host || !embedded_host->message_box)
		return 0;
	return embedded_host->message_box(embedded_host->user, title, message, yes_no);
}

const char *xsystem4_host_shader(const char *path)
{
	return embedded_host->shader(embedded_host->user, path);
}

int xsystem4_host_init_graphics(int width, int height)
{
	return embedded_host->init_graphics(embedded_host->user, width, height);
}

unsigned xsystem4_host_framebuffer(void)
{
	return embedded_host->framebuffer(embedded_host->user);
}

void xsystem4_host_present(int width, int height)
{
	embedded_host->present(embedded_host->user, width, height);
	xsystem4_host_checkpoint();
}

static void embedded_error(const char *message)
{
	if (embedded_host && embedded_host->log)
		embedded_host->log(embedded_host->user, message);
}

static void apply_host_encoding(const char *encoding, bool fixed)
{
	if (!encoding || !*encoding)
		return;
	if (fixed) {
		set_encoding(encoding);
	} else if (config.text_encoding == TEXT_ENCODING_AUTO) {
		// The host only sampled the INI. A preloaded UTF-8 AIN must be
		// converted to the same GBK bytes as the EX and archive keys.
		sys4_set_text_gbk(sys4_source_is_utf8 || !strcasecmp(encoding, "GBK"));
	}
}

int xsystem4_host_run(const struct xsystem4_host *host, const char *game,
		const char *save_directory, const char *font, const char *encoding)
{
	embedded_host = host;
	embedded_exit_code = 0;
	cleanup_stage = 0;
	vm_running = false;
	sys_error_handler = embedded_error;
	sys_exit_handler = xsystem4_host_exit;
	set_utf8_release(false);
	sys4_set_text_gbk(false);
	if (!setjmp(embedded_exit)) {
		if (host->fixed_encoding && encoding)
			set_encoding(encoding);
		if (!config_init_with_dir(game))
			ERROR("No System40.ini or AliceStart.ini in %s", game);
		if (config.view_width < 1 || config.view_height < 1 ||
				config.view_width > 8192 || config.view_height > 8192)
			ERROR("Invalid game resolution");
		free(config.home_dir);
		config.home_dir = xstrdup(save_directory);
		read_user_config();
		apply_host_encoding(encoding, host->fixed_encoding != 0);
		free(config.save_dir);
		config.save_dir = xstrdup(save_directory);
		bool host_default_font = !config.font_paths[0];
		if (font && *font) {
			for (int i = 0; i < 2; i++) {
				if (!config.font_paths[i]) config.font_paths[i] = xstrdup(font);
			}
		}
		int error;
		char *path = resolve_configured_ain_path(NULL);
		if (!path) ERROR("AIN script does not exist: %s", config.ain_filename);
		free(config.ain_basename_utf8);
		config.ain_basename_utf8 = xstrdup(path_basename(path));
		ain = open_game_ain(path, &error);
		free(path);
		if (!ain) ERROR("%s", ain_strerror(error));
		// A script measuring individual letters needs the proportional glyphs
		// from its own FNL. The host default is a fallback, not a font override.
		int chipmunk = ain_get_library(ain, "ChipmunkSpriteEngine");
		config.prefer_fnl_metrics = host_default_font && chipmunk >= 0
			&& ain_get_library_function(ain, chipmunk, "SP_GetTextWidthFloat") >= 0;
		mkdir_p(config.save_dir);
		savedir_begin_memory_session();
		configure_game_text(ain);
		asset_manager_init();
		embedded_exit_code = vm_execute_ain(ain);
		xsystem4_host_game_exit(embedded_exit_code);
	}
	/* Advance before each cleanup: a fatal module finalizer must not recurse. */
	while (cleanup_stage < 8) {
		switch (cleanup_stage++) {
		case 0:
			if (vm_running) { vm_running = false; xsystem4_vm_shutdown(); }
			break;
		case 1: audio_end_session(); mixer_fini(); break;
		case 2: xsystem4_libraries_destroy(); break;
		case 3: gfx_font_fini(); break;
		case 4: gfx_fini(); break;
		case 5: asset_manager_fini(); break;
		case 6: if (ain) ain_free(ain); ain = NULL; break;
		case 7:
			ini_abort_parse();
			page_end_session();
			modifier_end_session();
			savedir_cleanup_memory_saves();
			input_end_session();
			sys4_reset_text_dict();
			sys4_reset_mai_word_table();
			clear_preloaded_ain();
			reset_config();
			input_reset();
			break;
		}
	}
	embedded_host = NULL;
	sys_error_handler = NULL;
	sys_exit_handler = NULL;
	return embedded_exit_code;
}
