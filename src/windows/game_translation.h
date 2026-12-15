#ifndef ALICEHUB_GAME_TRANSLATION_H
#define ALICEHUB_GAME_TRANSLATION_H

#pragma push_macro("ERROR")
#pragma push_macro("NOGDI")
#pragma push_macro("NOMINMAX")
#undef ERROR
#define NOGDI
#define NOMINMAX
#include <windows.h>
#pragma pop_macro("NOMINMAX")
#pragma pop_macro("NOGDI")
#pragma pop_macro("ERROR")
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

#define ALICEHUB_TRANSLATION_MAX 8192

static inline int alicehub_translation_mode(void)
{
	static int mode = -1;
	if (mode < 0) {
		const char *name = getenv("ALICEHUB_TRANSLATION_MODE");
		mode = !name || !getenv("ALICEHUB_TRANSLATION_PIPE") ? 0 :
			!strcmp(name, "inject") ? 'I' : !strcmp(name, "subtitles") ? 'S' : 0;
	}
	return mode;
}

static inline char *alicehub_translation_request(char kind, const char *text, bool (*pump)(void))
{
	if (!text || !*text || !alicehub_translation_mode())
		return NULL;
	size_t len = strlen(text);
	if (len > ALICEHUB_TRANSLATION_MAX)
		return NULL;
	const char *name = getenv("ALICEHUB_TRANSLATION_PIPE");
	if (strlen(name) != 53 || strncmp(name, "AliceHub-translation-", 21) ||
		strspn(name + 21, "0123456789abcdef") != 32)
		return NULL;
	char path[64] = "\\\\.\\pipe\\";
	strcat(path, name);
	HANDLE pipe = CreateFileA(path, GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, NULL);
	if (pipe == INVALID_HANDLE_VALUE)
		return NULL;
	OVERLAPPED io = {0};
	io.hEvent = CreateEventW(NULL, TRUE, FALSE, NULL);
	if (!io.hEvent) {
		CloseHandle(pipe);
		return NULL;
	}
	char buffer[ALICEHUB_TRANSLATION_MAX + 1];
	buffer[0] = kind;
	memcpy(buffer + 1, text, len);
	DWORD count = 0;
	BOOL ok = WriteFile(pipe, buffer, (DWORD)len + 1, &count, &io);
	if (!ok && GetLastError() == ERROR_IO_PENDING) {
		if (WaitForSingleObject(io.hEvent, 20) != WAIT_OBJECT_0)
			CancelIo(pipe);
		ok = GetOverlappedResult(pipe, &io, &count, TRUE);
	}
	char *result = NULL;
	if (ok && kind != 'S') {
		ResetEvent(io.hEvent);
		ok = ReadFile(pipe, buffer, ALICEHUB_TRANSLATION_MAX, &count, &io);
		if (!ok && GetLastError() == ERROR_IO_PENDING) {
			const char *timeout = getenv("ALICEHUB_TRANSLATION_TIMEOUT");
			int seconds = timeout ? atoi(timeout) : 20;
			DWORD budget = kind == 'C' ? 100 : (seconds >= 5 && seconds <= 60 ? seconds + 1 : 21) * 1000;
			DWORD start = GetTickCount();
			while (WaitForSingleObject(io.hEvent, 15) == WAIT_TIMEOUT) {
				if (GetTickCount() - start >= budget || (pump && !pump())) {
					CancelIo(pipe);
					break;
				}
			}
			ok = GetOverlappedResult(pipe, &io, &count, TRUE);
		}
		if (ok && count && !memchr(buffer, 0, count)) {
			result = (char *)malloc(count + 1);
			if (result) {
				memcpy(result, buffer, count);
				result[count] = '\0';
			}
		}
	}
	CloseHandle(io.hEvent);
	CloseHandle(pipe);
	return result;
}

#endif
