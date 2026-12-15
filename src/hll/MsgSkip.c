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
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
#include <SDL.h>

#include "system4.h"
#include "system4/ain.h"
#include "system4/file.h"
#include "system4/little_endian.h"
#include "system4/string.h"
#include "system4/utfsjis.h"

#include "savedata.h"
#include "vm.h"
#include "xsystem4.h"

#include "hll.h"

static bool enabled = false;
static int state = 0;

static char *save_path;
static uint8_t *flags;
static int nr_flags;
static bool save_hook_registered = false;
static bool msk_format = false;
static char *msk_key = NULL;
static bool msk_has_adv_flags = false;

struct adv_skip_entry {
	char *name;
	int version;
	int step;
};
static struct adv_skip_entry *adv_flags;
static size_t nr_adv_flags;

static void free_adv_flags(void)
{
	for (size_t i = 0; i < nr_adv_flags; i++)
		free(adv_flags[i].name);
	free(adv_flags);
	adv_flags = NULL;
	nr_adv_flags = 0;
}

static void msgskip_save(void)
{
	if (!save_path || !flags)
		return;

	char *tmp_path = NULL;
	FILE *f = atomic_save_open(save_path, "wb", &tmp_path);
	if (!f) {
		WARNING("fopen: '%s': %s", display_utf0(save_path), strerror(errno));
		return;
	}

	size_t bytes = (size_t)((nr_flags + 7) / 8);
	bool ok = true;
	if (msk_format) {
		/* Native System 4.2/4.3 MsgSkip.msk ("MSK\0") format:
		 *   "MSK\0", i32 version(0), cstr key, i32 nr_messages, u32 nr_bytes, u8 bitset[nr_bytes]
		 *   [System 4.3: i32 nr_adv_flags, (cstr adv_name, i32 version, i32 step)[nr_adv_flags]]
		 */
		const char *key = msk_key ? msk_key : "";
		size_t key_len = strlen(key) + 1;
		uint8_t hdr[8] = { 'M', 'S', 'K', '\0', 0, 0, 0, 0 };
		uint8_t sz[8];
		LittleEndian_putDW(sz, 0, nr_flags);
		LittleEndian_putDW(sz, 4, (uint32_t)bytes);
		ok = fwrite(hdr, sizeof(hdr), 1, f) == 1 &&
			fwrite(key, key_len, 1, f) == 1 &&
			fwrite(sz, sizeof(sz), 1, f) == 1 &&
			(bytes == 0 || fwrite(flags, bytes, 1, f) == 1);
		if (ok && (msk_has_adv_flags || nr_adv_flags > 0)) {
			uint8_t nbuf[4];
			LittleEndian_putDW(nbuf, 0, (uint32_t)nr_adv_flags);
			ok = fwrite(nbuf, 4, 1, f) == 1;
			for (size_t i = 0; ok && i < nr_adv_flags; i++) {
				const char *aname = adv_flags[i].name ? adv_flags[i].name : "";
				uint8_t vs[8];
				LittleEndian_putDW(vs, 0, (uint32_t)adv_flags[i].version);
				LittleEndian_putDW(vs, 4, (uint32_t)adv_flags[i].step);
				ok = fwrite(aname, strlen(aname) + 1, 1, f) == 1 &&
					fwrite(vs, sizeof(vs), 1, f) == 1;
			}
		}
	} else {
		uint8_t header[4];
		LittleEndian_putDW(header, 0, nr_flags);
		ok = fwrite(header, sizeof(header), 1, f) == 1 &&
			(bytes == 0 || fwrite(flags, bytes, 1, f) == 1);
	}
	if (!ok) {
		atomic_save_abort(f, tmp_path);
		return;
	}
	atomic_save_commit(f, save_path, tmp_path, false);
}

#if defined(__ANDROID__) && !defined(XSYSTEM4_EMBEDDED)
static int msgskip_event_handler(possibly_unused void *user_data, SDL_Event *e) {
	switch (e->type) {
	case SDL_APP_WILLENTERBACKGROUND:
		msgskip_save();
		break;
	}
	return 0;
}
#endif

static int MsgSkip_Init(struct string *name)
{
	if (!name)
		return 0;

	if (flags && save_path)
		msgskip_save();
	free(flags);
	flags = NULL;
	free(save_path);
	save_path = NULL;
	free(msk_key);
	msk_key = NULL;
	msk_format = false;
	msk_has_adv_flags = false;
	free_adv_flags();

	nr_flags = ain && ain->nr_messages > 0 ? ain->nr_messages : 0;
	size_t alloc_bytes = (size_t)((nr_flags + 7) / 8);
	flags = xcalloc(alloc_bytes ? alloc_bytes : 1, 1);

	int msgskip_lib = ain ? ain_get_library(ain, "MsgSkip") : -1;
	if (msgskip_lib >= 0 && ain_get_library_function(ain, msgskip_lib, "SetAdvFlag") >= 0)
		msk_has_adv_flags = true;

	// Most games have system.GetSaveFolderName() prepended to `name`, but some
	// games pass a constant string "SaveData\\MsgSkip.asd". If you pass it to
	// savedir_path() as it is, "SaveData/" will be duplicated, so remove it.
	const char *rel = !strncmp(name->text, "SaveData\\", 9) ? name->text + 9 : name->text;
	save_path = savedir_path(rel);
	size_t rel_len = strlen(rel);
	if (rel_len >= 4 && !strcasecmp(rel + rel_len - 4, ".msk"))
		msk_format = true;

	size_t data_size;
	uint8_t *data = file_read(save_path, &data_size);
	if (data) {
		if (data_size >= 16 && !memcmp(data, "MSK\0", 4)) {
			/* Native System 4.2/4.3 MsgSkip.msk ("MSK\0") format */
			int32_t ver = (int32_t)LittleEndian_getDW(data, 4);
			const uint8_t *key_nul = (ver == 0) ? memchr(data + 8, 0, data_size - 8) : NULL;
			size_t pos = key_nul ? (size_t)(key_nul - data) + 1 : 0;
			if (ver != 0 || !key_nul || data_size - pos < 8) {
				WARNING("Corrupted MsgSkip file '%s'", display_utf0(save_path));
			} else {
				msk_format = true;
				msk_key = xstrdup((const char *)(data + 8));
				int32_t n = (int32_t)LittleEndian_getDW(data, pos);
				uint32_t nbytes = LittleEndian_getDW(data, pos + 4);
				pos += 8;
				if (n < 0 || nbytes > data_size - pos ||
						(uint64_t)nbytes < ((uint64_t)(uint32_t)n + 7) / 8) {
					WARNING("Corrupted MsgSkip file '%s'", display_utf0(save_path));
				} else {
					int copy_msgs = n > nr_flags ? nr_flags : n;
					size_t copy_bytes = (size_t)(((uint64_t)(uint32_t)copy_msgs + 7) / 8);
					if (copy_bytes > nbytes)
						copy_bytes = nbytes;
					if (copy_bytes > 0)
						memcpy(flags, data + pos, copy_bytes);
					pos += nbytes;
					/* Optional System 4.3 trailing adv_flags table */
					if (data_size - pos >= 4) {
						int32_t nr_adv = (int32_t)LittleEndian_getDW(data, pos);
						pos += 4;
						if (nr_adv >= 0 && nr_adv <= 1000000) {
							size_t scan = pos;
							bool adv_ok = true;
							for (int32_t i = 0; i < nr_adv; i++) {
								const uint8_t *nul = memchr(data + scan, 0, data_size - scan);
								if (!nul) { adv_ok = false; break; }
								scan = (size_t)(nul - data) + 1;
								if (data_size - scan < 8) { adv_ok = false; break; }
								scan += 8;
							}
							if (adv_ok && scan == data_size) {
								msk_has_adv_flags = true;
								if (nr_adv > 0) {
									adv_flags = xcalloc((size_t)nr_adv, sizeof(*adv_flags));
									for (int32_t i = 0; i < nr_adv; i++) {
										const char *aname = (const char *)(data + pos);
										size_t alen = strlen(aname);
										pos += alen + 1;
										adv_flags[nr_adv_flags].name = xstrdup(aname);
										adv_flags[nr_adv_flags].version = (int32_t)LittleEndian_getDW(data, pos);
										adv_flags[nr_adv_flags].step = (int32_t)LittleEndian_getDW(data, pos + 4);
										pos += 8;
										nr_adv_flags++;
									}
								}
							}
						}
					}
				}
			}
		} else if (ain && ain->nr_messages > 0 && data_size == (size_t)ain->nr_messages) {
			// Migrate from the old format.
			for (size_t i = 0; i < data_size; i++) {
				if (data[i])
					flags[i >> 3] |= 0x80 >> (i & 7);
			}
		} else if (data_size < 4) {
			WARNING("Corrupted MsgSkip file '%s'", display_utf0(save_path));
		} else {
			int n = LittleEndian_getDW(data, 0);
			if (n < 0 || (size_t)(((uint64_t)(uint32_t)n + 7) / 8) != data_size - 4) {
				WARNING("Corrupted MsgSkip file '%s'", display_utf0(save_path));
			} else if (n != nr_flags) {
				WARNING("Incorrect size for MsgSkip file '%s'", display_utf0(save_path));
				if (n > nr_flags)
					n = nr_flags;
				if (n > 0)
					memcpy(flags, data + 4, (size_t)((n + 7) / 8));
			} else if (nr_flags > 0) {
				memcpy(flags, data + 4, (size_t)((nr_flags + 7) / 8));
			}
		}
		free(data);
	}
	if (!save_hook_registered) {
#if defined(__ANDROID__) && !defined(XSYSTEM4_EMBEDDED)
		SDL_AddEventWatch(msgskip_event_handler, NULL);
#elif !defined(ALICEHUB_IOS) && !defined(XSYSTEM4_EMBEDDED)
		atexit(msgskip_save);
#endif
		save_hook_registered = true;
	}
	savedata_set_background_flush_hook(msgskip_save);
	return 1;
}

static void MsgSkip_SetFlag(int msgnum)
{
	if (!flags || msgnum < 0 || msgnum >= nr_flags)
		return;
	flags[msgnum >> 3] |= 0x80 >> (msgnum & 7);
}

bool msgskip_get_flag(int msgnum)
{
	if (!flags || msgnum < 0 || msgnum >= nr_flags)
		return false;
	return !!(flags[msgnum >> 3] & (0x80 >> (msgnum & 7)));
}

static int MsgSkip_GetFlag(int msgnum)
{
	return msgskip_get_flag(msgnum) ? 1 : 0;
}

static void MsgSkip_SetEnable(int enable)
{
	enabled = !!enable;
}

static int MsgSkip_GetEnable(void)
{
	return enabled;
}

static void MsgSkip_SetState(int _state)
{
	state = _state;
}

static int MsgSkip_GetState(void)
{
	return state;
}

bool msgskip_is_active(void)
{
	return enabled && state != 0;
}

HLL_WARN_UNIMPLEMENTED( , void, MsgSkip, UseFlag, int use);
HLL_WARN_UNIMPLEMENTED(0, int,  MsgSkip, GetNumofMsg, void);
HLL_WARN_UNIMPLEMENTED(0, int,  MsgSkip, GetNumofFlag, void);

static void MsgSkip_PreLink(void)
{
	int libno = ain_get_library(ain, "MsgSkip");
	assert(libno >= 0);
	if (ain_get_library_function(ain, libno, "Init") < 0) {
		char *msk_path = savedir_path("MsgSkip.msk");
		char *asd_path = savedir_path("MsgSkip.asd");
		const char *chosen = "MsgSkip.asd";
		if (msk_path && file_exists(msk_path))
			chosen = "MsgSkip.msk";
		else if (asd_path && file_exists(asd_path))
			chosen = "MsgSkip.asd";
		else if (AIN_VERSION_GTE(ain, 6, 0))
			chosen = "MsgSkip.msk";
		free(msk_path);
		free(asd_path);
		struct string *name = cstr_to_string(chosen);
		MsgSkip_Init(name);
		free_string(name);
	}
}

static void MsgSkip_SetAdvFlag(struct string *adv_name, int version, int step)
{
	if (!adv_name)
		return;
	for (size_t i = 0; i < nr_adv_flags; i++) {
		if (adv_flags[i].version == version && adv_flags[i].step == step
				&& !strcmp(adv_flags[i].name, adv_name->text))
			return;
	}
	adv_flags = xrealloc(adv_flags, (nr_adv_flags + 1) * sizeof(*adv_flags));
	adv_flags[nr_adv_flags].name = xstrdup(adv_name->text);
	adv_flags[nr_adv_flags].version = version;
	adv_flags[nr_adv_flags].step = step;
	nr_adv_flags++;
}

bool msgskip_get_adv_flag(const char *adv_name, int version, int step)
{
	if (!adv_name || !adv_name[0])
		return false;
	for (size_t i = 0; i < nr_adv_flags; i++) {
		if (adv_flags[i].version == version && adv_flags[i].step == step
				&& !strcmp(adv_flags[i].name, adv_name))
			return true;
	}
	return false;
}

static int MsgSkip_GetAdvFlag(struct string *adv_name, int version, int step)
{
	return (adv_name && msgskip_get_adv_flag(adv_name->text, version, step)) ? 1 : 0;
}

static void MsgSkip_ModuleFini(void)
{
	savedata_set_background_flush_hook(NULL);
	msgskip_save();
#if defined(__ANDROID__) && !defined(XSYSTEM4_EMBEDDED)
	if (save_hook_registered) {
		SDL_DelEventWatch(msgskip_event_handler, NULL);
		save_hook_registered = false;
	}
#endif
	free(flags);
	flags = NULL;
	nr_flags = 0;
	free(save_path);
	save_path = NULL;
	free(msk_key);
	msk_key = NULL;
	msk_format = false;
	msk_has_adv_flags = false;
	free_adv_flags();
	enabled = false;
	state = 0;
}

HLL_LIBRARY(MsgSkip,
	    HLL_EXPORT(_PreLink, MsgSkip_PreLink),
	    HLL_EXPORT(_ModuleFini, MsgSkip_ModuleFini),
	    HLL_EXPORT(Init, MsgSkip_Init),
	    HLL_EXPORT(UseFlag, MsgSkip_UseFlag),
	    HLL_EXPORT(SetEnable, MsgSkip_SetEnable),
	    HLL_EXPORT(SetState, MsgSkip_SetState),
	    HLL_EXPORT(SetFlag, MsgSkip_SetFlag),
	    HLL_EXPORT(SetAdvFlag, MsgSkip_SetAdvFlag),
	    HLL_EXPORT(GetEnable, MsgSkip_GetEnable),
	    HLL_EXPORT(GetState, MsgSkip_GetState),
	    HLL_EXPORT(GetFlag, MsgSkip_GetFlag),
	    HLL_EXPORT(GetAdvFlag, MsgSkip_GetAdvFlag),
	    HLL_EXPORT(GetNumofMsg, MsgSkip_GetNumofMsg),
	    HLL_EXPORT(GetNumofFlag, MsgSkip_GetNumofFlag));

HLL_QUIET_UNIMPLEMENTED(, void, vmMsgSkip, Init, void *imainsystem);

static int vmMsgSkip_EnumHandle(void)
{
	return flags ? 1 : 0;
}

static int vmMsgSkip_Open(struct string *fname, possibly_unused int option)
{
	return MsgSkip_Init(fname);
}

static void vmMsgSkip_Close(possibly_unused int handle)
{
	msgskip_save();
	free(flags);
	flags = NULL;
	nr_flags = 0;
	free(save_path);
	save_path = NULL;
}

static int vmMsgSkip_Query(possibly_unused int handle, int msgnum)
{
	int r = MsgSkip_GetFlag(msgnum);
	// vmMsgSkip does not have an explicit set function.
	MsgSkip_SetFlag(msgnum);
	return state && r;
}

HLL_LIBRARY(vmMsgSkip,
	    HLL_EXPORT(_ModuleFini, MsgSkip_ModuleFini),
	    HLL_EXPORT(Init, vmMsgSkip_Init),
	    HLL_EXPORT(EnumHandle, vmMsgSkip_EnumHandle),
	    HLL_EXPORT(Open, vmMsgSkip_Open),
	    HLL_EXPORT(Close, vmMsgSkip_Close),
	    HLL_EXPORT(Query, vmMsgSkip_Query),
	    HLL_EXPORT(SetEnable, MsgSkip_SetEnable),
	    HLL_EXPORT(SetState, MsgSkip_SetState),
	    HLL_EXPORT(GetEnable, MsgSkip_GetEnable),
	    HLL_EXPORT(GetState, MsgSkip_GetState)
	    );
